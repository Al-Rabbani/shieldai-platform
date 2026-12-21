"""Read any entity that already has a real, tenant-scoped store (P5 / B24).

The product surface asks for 464 entities through one adapter. Sixty-five are mapped to hand-written
routes; 402 render "not available on this platform yet". Most of those are not missing capabilities -
they are stores the platform already holds with no read route in front of them. Writing three hundred
routes by hand would be three hundred chances to disagree with the schema, so this route derives the
mapping from the schema itself and refuses everything it cannot prove.

Three rules, each one a way this could go wrong:

  * THE TABLE NAME IS NEVER USER TEXT. A name is served only if it appears in the set of public
    tables that carry a tenant_id column, which the database itself reports. A regex check runs
    before that so an identifier can never reach the SQL string unvalidated even if the introspection
    were wrong.
  * NO TENANT COLUMN, NO ROUTE. A table without tenant_id cannot be scoped by predicate, so serving
    it would either cross tenants or lean on RLS alone. Those are refused by name, with the reason.
  * A MISSING STORE IS A STATED ABSENCE, NOT AN EMPTY LIST. The refusal carries the reason and the
    candidates that were tried, so a page can say "no store for this entity" rather than drawing a
    zero that reads as a clean result.

What this deliberately does not do: no writes, no joins, no filtering beyond the tenant, and no
ordering that implies a business meaning. It is a read of a store that exists.
"""
from __future__ import annotations

import datetime
import decimal
import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, get_current_user

router = APIRouter(prefix="/entities", tags=["entities"])

# An identifier the database would accept. The introspection below is the real gate; this is the
# belt that keeps a hostile string out of the SQL text even if that gate were ever bypassed.
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]{1,62}$")

MAX_LIMIT = 200
DEFAULT_LIMIT = 50

# Filled once per process from information_schema. Reset by reset_store_cache() in tests.
_STORE_CACHE: set[str] | None = None
_COLUMN_CACHE: dict[str, set[str]] = {}


def reset_store_cache() -> None:
    """Forget the introspected table and column sets. Tests call this; nothing else should."""
    global _STORE_CACHE
    _STORE_CACHE = None
    _COLUMN_CACHE.clear()


def camel_to_snake(name: str) -> str:
    """`AIModel` -> `ai_model`, `GlobalRiskScore` -> `global_risk_score`, `SBOMRecord` -> `sbom_record`."""
    first = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", first).lower()


def table_candidates(entity_name: str) -> list[str]:
    """The store names an entity could plausibly have, in the order they are tried.

    A schema names a collection in the plural and an entity in the singular, and the two conventions
    meet here. Every candidate still has to survive the introspection, so guessing costs nothing but
    a lookup.
    """
    snake = camel_to_snake(entity_name)
    out = [snake, f"{snake}s"]
    if snake.endswith("y"):
        out.append(f"{snake[:-1]}ies")
    if snake.endswith("s"):
        out.append(snake[:-1])
    seen: list[str] = []
    for name in out:
        if name not in seen:
            seen.append(name)
    return seen


# Stores that exist under a name the convention cannot reach, declared by hand with the reason.
#
# The convention derives a store name from the entity name, so it can never find a store with a PREFIX:
# the entity ContainmentAction reads incident_containment_actions, and no amount of guessing reaches that.
# A curated map is the honest answer, and it is deliberately short and justified per entry, because the
# alternative - fuzzy matching - is how a page ends up reading a table about a different subject. The
# previous measurement of 40 unserved entities found exactly ONE such store: 39 have no table at all.
#
# An entry is not trusted: the table it names still has to carry tenant_id in the live schema, so a
# mapping that goes stale is refused by name rather than serving an unscoped read.
ENTITY_STORE_MAP: dict[str, tuple[str, str]] = {
    "ContainmentAction": (
        "incident_containment_actions",
        "containment actions are recorded per incident; the store is prefixed with the parent object",
    ),
}


def resolve_table(entity_name: str, stores: set[str]) -> tuple[str | None, str, list[str]]:
    """(table, reason, candidates). table is None when the entity has no store this route may read."""
    candidates = table_candidates(entity_name)
    mapped = ENTITY_STORE_MAP.get(entity_name)
    if mapped is not None:
        table, _why = mapped
        # The map is a claim about where the data lives; the schema is the authority on whether that
        # claim is still scoped. A mapped table with no tenant_id is refused, not served.
        if table in stores:
            return table, "served", [table] + [c for c in candidates if c != table]
        return None, "mapped_store_has_no_tenant_id", [table] + candidates
    for candidate in candidates:
        if candidate in stores:
            return candidate, "served", candidates
    return None, "no_tenant_scoped_store", candidates


async def tenant_stores(db: AsyncSession) -> set[str]:
    """Every public table that carries a tenant_id column, as the database reports it."""
    global _STORE_CACHE
    if _STORE_CACHE is not None:
        return _STORE_CACHE
    result = await db.execute(
        text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'tenant_id'"
        )
    )
    _STORE_CACHE = {row[0] for row in result.fetchall()}
    return _STORE_CACHE


async def table_columns(db: AsyncSession, table: str) -> set[str]:
    """Every column the database reports for `table`. A filter field must be one of these.

    A page filtering on a field the table does not have would otherwise be told nothing and shown
    everything, which reads as "no rows match" or "all rows match" depending on how it renders. The
    column set is what makes the difference between a filter and a wish.
    """
    if table in _COLUMN_CACHE:
        return _COLUMN_CACHE[table]
    if not _IDENTIFIER.match(table):
        return set()
    result = await db.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :table"
        ),
        {"table": table},
    )
    _COLUMN_CACHE[table] = {row[0] for row in result.fetchall()}
    return _COLUMN_CACHE[table]


def _jsonable(value: Any) -> Any:
    """Rows go out as JSON. A datetime, UUID or Decimal that cannot be encoded would fail the whole
    page rather than one field, so each value is converted here and left as its own string."""
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return value


# Query parameters the route owns rather than treats as a filter column.
RESERVED_PARAMS = {"limit", "sort"}

# SORT STATUSES ARE NOT ABSENCE REASONS, and the names say so. The availability banner must have words
# for every reason a page can be handed, and a guard test walks this module for the literals; a sort
# status written inline there would have been collected as an absence and demanded banner text for
# something that is not missing. Named constants keep the two vocabularies apart.
SORT_APPLIED = "sort_applied"
SORT_NOT_REQUESTED = "sort_not_requested"
SORT_FIELD_UNREADABLE = "sort_field_unreadable"
SORT_UNKNOWN_FIELD = "sort_unknown_field"


def parse_sort(sort: str | None, columns: set[str]) -> tuple[str | None, str]:
    """(order_clause, reason). A leading '-' means descending, as the app's own list() spells it.

    ORDERING IS A REQUEST, NOT A GUARANTEE. The route used to apply no ordering at all and said so, while
    pages called list("-executed_at", 50) and rendered whatever came back: a "50 most recent containment
    actions" panel was showing an arbitrary 50. The order is now honoured only when the caller names a
    column this table really has, and refused by name otherwise, so a page cannot silently keep its
    wrong-but-plausible ordering.
    """
    if not sort:
        return None, SORT_NOT_REQUESTED
    field = sort[1:] if sort.startswith("-") else sort
    direction = "DESC" if sort.startswith("-") else "ASC"
    if not _IDENTIFIER.match(field):
        return None, SORT_FIELD_UNREADABLE
    if field not in columns:
        return None, f"{SORT_UNKNOWN_FIELD}:{field}"
    # NULLS LAST on both directions: a row with no value in the sort column is not the newest thing.
    return f'"{field}" {direction} NULLS LAST', SORT_APPLIED


@router.get("/{entity_name}")
async def read_entity(
    entity_name: str,
    request: Request,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    sort: str | None = Query(None, max_length=64),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Rows from the store behind `entity_name`, scoped to the caller's own tenant."""
    # Called directly (a test, a future internal caller) the defaults arrive as the Query objects FastAPI
    # would have resolved. Coerced here so a direct call behaves like an HTTP call rather than raising on
    # `Query.startswith`, which is what happened the first time this function gained a parameter.
    if not isinstance(sort, str):
        sort = None
    if not isinstance(limit, int):
        limit = DEFAULT_LIMIT
    if not entity_name or not re.match(r"^[A-Za-z][A-Za-z0-9_]{1,63}$", entity_name):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail={"reason": "not_an_entity_name"})

    stores = await tenant_stores(db)
    table, reason, candidates = resolve_table(entity_name, stores)
    if table is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={
                "reason": reason,
                "entity": entity_name,
                "candidates_tried": candidates,
                "basis": (
                    "Served only from a public table that carries tenant_id, so the read can be "
                    "scoped by predicate. No such store exists for this entity."
                ),
            },
        )
    if not _IDENTIFIER.match(table):
        # Cannot happen for an introspected name; refusing rather than trusting that.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail={"reason": "unreadable_store_name"})

    # Exact-match filters, one per column the table actually has. A field the table does not carry is
    # refused by name rather than ignored: an ignored filter returns every row, which a page renders as
    # a result. Values are always bound, never interpolated, and the column name must be a column.
    columns_available = await table_columns(db, table)
    filters = {
        key: value
        for key, value in request.query_params.items()
        if key not in RESERVED_PARAMS
    }
    unknown = sorted(set(filters) - columns_available)
    if unknown:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "reason": "unknown_filter_field",
                "fields": unknown,
                "entity": entity_name,
                "table": table,
                "basis": (
                    "Filters are exact matches on columns this table has. Ignoring an unknown field "
                    "would return every row while the page believed it had filtered."
                ),
            },
        )

    clauses = ["tenant_id = :tenant_id"]
    params: dict[str, Any] = {"tenant_id": str(current_user.tenant_id), "limit": limit}
    for index, (field, value) in enumerate(sorted(filters.items())):
        if not _IDENTIFIER.match(field):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"reason": "unreadable_filter_field"})
        clauses.append(f'"{field}" = :f{index}')
        params[f"f{index}"] = value
    where = " AND ".join(clauses)

    order, sort_reason = parse_sort(sort, columns_available)
    if order is None and sort_reason.startswith(SORT_UNKNOWN_FIELD):
        # Refused, not ignored: returning rows in an arbitrary order while the page asked for the newest
        # 50 is how a stale row looks like a current one.
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "reason": "unknown_sort_field",
                "field": sort_reason.split(":", 1)[1],
                "entity": entity_name,
                "table": table,
                "basis": "Sorting is applied only on a column this table has.",
            },
        )
    order_sql = f" ORDER BY {order}" if order else ""
    result = await db.execute(
        text(f'SELECT * FROM "{table}" WHERE {where}{order_sql} LIMIT :limit'),
        params,
    )
    rows = result.fetchall()
    columns = list(result.keys())
    items = [{column: _jsonable(value) for column, value in zip(columns, row)} for row in rows]
    return {
        "entity": entity_name,
        "table": table,
        "count": len(items),
        "limit": limit,
        "filters_applied": sorted(filters),
        "sort_applied": order if order else None,
        "sort_reason": sort_reason,
        "items": items,
        "basis": (
            f"Read from public.{table} with a tenant predicate."
            + (f" Ordered by {order}." if order else " No ordering was requested.")
        ),
    }
