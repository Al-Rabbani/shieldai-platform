"""The entity store projection must stay a measurement, not a memory.

GET /entities/<Name> serves any table carrying tenant_id, and 402 of the frontend's entities have no
explicit route. How many of those the store can answer is the difference between "B24 is nearly done"
and "B24 needs a different plan", so the number is recomputed here from the adapter, the frontend and
the migrations, and compared to the committed projection.

Measured 21 Dec 2026: 5 of the 402 map to a table a migration declares with tenant_id, 1 maps to a
table declared without one, and 396 map to nothing a migration declares. That is the finding: the
frontend's entity vocabulary is Base44 schema names, the platform's tables are different names, and
the overlap is six. The store route cannot close the 402 by itself.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROJECTION = REPO / "docs" / "product-surface" / "entity-store-projection.json"
SCRIPT = REPO / "scripts" / "ops" / "project_entity_coverage.py"


def _recomputed() -> dict:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--json"],
        capture_output=True,
        text=True,
        check=True,
        cwd=REPO,
    )
    return json.loads(result.stdout)


def test_the_committed_projection_matches_a_fresh_measurement():
    committed = json.loads(PROJECTION.read_text(encoding="utf-8"))
    fresh = _recomputed()
    assert committed["entities_used"] == fresh["entities_used"]
    assert committed["entities_mapped"] == fresh["entities_mapped"]
    assert committed["entities_unserved"] == fresh["entities_unserved"]
    assert committed["store_candidates"] == fresh["store_candidates"]
    assert committed["declared_without_tenant_id"] == fresh["declared_without_tenant_id"]
    assert committed["undeclared_table"] == fresh["undeclared_table"]


def test_the_three_buckets_account_for_every_unserved_entity():
    """A bucket that silently drops names is how a projection becomes a guess."""
    fresh = _recomputed()
    assert (
        fresh["store_candidates"]
        + fresh["declared_without_tenant_id"]
        + fresh["undeclared_table"]
        == fresh["entities_unserved"]
    )


def test_the_projection_says_what_it_is_not():
    """The basis is part of the number: 145 tables were restored and 76 are declared, so 'undeclared'
    is not 'absent'."""
    fresh = _recomputed()
    basis = fresh["basis"].lower()
    assert "not a measurement of the live schema" in basis
    assert "145" in basis and "76" in basis


def test_a_plural_table_name_is_matched():
    """The platform names tables in the plural and the frontend names entities in the singular, so an
    exact comparison under-reports. Measured before the plural candidates existed: 1 match, not 6."""
    fresh = _recomputed()
    matched = {entry["entity"] for entry in fresh["store"]}
    assert "AccessReview" in matched, matched
    assert "AccessReviewItem" in matched, matched
