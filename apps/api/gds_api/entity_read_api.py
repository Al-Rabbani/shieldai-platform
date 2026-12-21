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


def resolve_table(entity_name: str, stores: set[str]) -> tuple[str | None, str, list[str]]:
    """(table, reason, candidates). table is None when the entity has no store this route may read."""
    candidates = table_candidates(entity_name)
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
RESERVED_PARAMS = {"limit"}


@router.get("/{entity_name}")
async def read_entity(
    entity_name: str,
    request: Request,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Rows from the store behind `entity_name`, scoped to the caller's own tenant."""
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

    result = await db.execute(
        text(f'SELECT * FROM "{table}" WHERE {where} LIMIT :limit'),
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
        "items": items,
        "basis": (
            f"Read from public.{table} with a tenant predicate. No ordering is applied because the "
            "schema carries no column whose order would mean anything here."
        ),
    }
