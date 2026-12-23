"""The platform's own data inventory: every table, its class, and the rule that put it there.

MEASURED 23 Dec 2026. pages/datafabric/DataFabricPage.jsx listed DataCatalog and reported "No catalogs
configured", and its banner said no catalog table exists. That was half wrong: data_inventory holds one row per
public table - table_name, classification, the rationale that produced it, row_count, column_count,
matched_signals, classified_at - written by scripts/ops/classify_data.py, which derives the class from a
deterministic rule set (docs/security/data-classification-rules.md) so a class can be re-derived and challenged.

So the catalog is served from there. It is NOT a fabric the page configures: a row is a discovered table on this
platform, not a source someone registered, and the four classes (restricted, regulated, confidential, internal)
plus 'unclassified' are the classifier's vocabulary, not a free-text field.

WHAT REMAINS ABSENT AND IS NOT FAKED HERE: there is no data_sources, data_lakes or data_quality_rules table, so
those three stay unserved. The page's "Register Source" form posted to a function that cannot run on this host,
and the rejection was never caught - a form that did nothing and said nothing - so the form is gone rather than
left failing.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, get_current_user

router = APIRouter(prefix="/data-fabric", tags=["data-fabric"])

DEFAULT_LIMIT = 100
MAX_LIMIT = 500

SORT_COLUMNS = {
    "classified_at": "classified_at",
    "-classified_at": "classified_at DESC",
    "created_date": "classified_at",
    "-created_date": "classified_at DESC",
    "table_name": "table_name",
    "-table_name": "table_name DESC",
    "row_count": "row_count",
    "-row_count": "row_count DESC",
}
DEFAULT_ORDER = "classified_at DESC, table_name"


def _tenant(user: CurrentUser) -> str:
    tid = getattr(user, "tenant_id", None)
    if not tid:
        raise HTTPException(403, "Token carries no tenant identity")
    return str(tid)


def order_by(sort: str | None) -> str:
    """A closed set: an unknown ordering is refused rather than silently replaced by the default."""
    if sort in (None, ""):
        return DEFAULT_ORDER
    if sort not in SORT_COLUMNS:
        raise HTTPException(
            400,
            f"sort '{sort}' is not an ordering this record supports; accepted: {sorted(SORT_COLUMNS)}",
        )
    return SORT_COLUMNS[sort]


def catalog_row(row: dict[str, Any]) -> dict[str, Any]:
    classified = row.get("classified_at")
    signals = row.get("matched_signals")
    return {
        "id": str(row.get("id")),
        # The page labels a catalog with `name`; here that is the table the classifier looked at.
        "name": row.get("table_name"),
        "table_name": row.get("table_name"),
        "catalog_type": "classified_table",
        "classification": row.get("classification"),
        "rationale": row.get("rationale"),
        "row_count": row.get("row_count"),
        "column_count": row.get("column_count"),
        "matched_signals": list(signals) if signals else [],
        "classified_at": classified.isoformat() if classified else None,
        # A catalog here is not a container of datasets and has no owner: these are the page's old fields, and
        # returning null states that rather than inventing counts.
        "dataset_count": None,
        "source_count": None,
        "owner": None,
    }


@router.get("/inventory")
async def list_inventory(
    sort: str | None = Query(None),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """The tenant's classified tables, most recently classified first."""
    ordering = order_by(sort)
    rows = (
        await db.execute(
            text(
                f"""
                SELECT id::text AS id, table_name, classification, rationale, row_count, column_count,
                       matched_signals, classified_at
                  FROM data_inventory
                 WHERE tenant_id = CAST(:tenant AS uuid)
                 ORDER BY {ordering}
                 LIMIT :limit
                """
            ),
            {"tenant": _tenant(current_user), "limit": limit},
        )
    ).mappings().all()
    return [catalog_row(dict(row)) for row in rows]
