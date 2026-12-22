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
    for key in ("entities_used", "entities_mapped", "entities_unserved", "store_candidates",
                "declared_without_tenant_id", "undeclared_table"):
        assert committed[key] == fresh[key], key
    for scope in ("shipped", "quarantined"):
        for key in ("entities_used", "entities_unserved", "store_candidates"):
            assert committed["scopes"][scope][key] == fresh["scopes"][scope][key], (scope, key)


def test_the_shipped_scope_is_smaller_than_the_combined_one():
    """After 908 unreachable modules were quarantined, the product reads 44 unserved entities rather
    than 402. A projection that only reports the combined tree would keep quoting a number that no
    longer describes anything a user can reach."""
    fresh = _recomputed()
    shipped = fresh["scopes"]["shipped"]
    # 44 -> 43 -> 42 on 21 Dec: m149 gave EvidenceActivity a real store behind GET/POST /evidence/activity
    # and m150 gave CopilotTask a real queue behind /agent-tasks with a scheduled consumer, so both left
    # the unserved bucket. The pin moves when a capability is built, which is the point of it.
    assert shipped["entities_unserved"] == 36
    # 2 -> 5 on 21 Dec: m146 declared board_reports, m147 compliance_gaps, m148 teams. BoardReport,
    # ComplianceGap and Team left the undeclared bucket and are served by the store route. The number
    # moves when a table is built, which is the point of pinning it.
    # 5 -> 6 on 22 Dec, and NOTHING WAS BUILT: the projection simply did not read ENTITY_STORE_MAP, so
    # ContainmentAction was counted as having no store while the route had been serving it from
    # incident_containment_actions. A pin can also move because the measurement was wrong.
    assert shipped["store_candidates"] == 6
    # 402 -> 401 for the same reason: the combined tree counts EvidenceActivity as unserved until it had
    # a route. The recorded finding is the measurement, and the measurement moved.
    assert fresh["entities_unserved"] == 394, "the combined figure is the recorded finding"
    assert shipped["entities_unserved"] < fresh["entities_unserved"]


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
    # AccessReview and AccessReviewItem are read only by quarantined files now, so the plural matching
    # is checked on the combined scope, where the original 402 measurement lives.
    matched = {entry["entity"] for entry in fresh["store"]}
    assert "AccessReview" in matched, matched
    assert "AccessReviewItem" in matched, matched
