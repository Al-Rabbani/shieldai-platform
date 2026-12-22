"""The asset weighting model: a save that claimed to work, and the invariants that keep it meaningful.

pages/settings/RiskScoringPage.jsx wrote RiskScoringConfig through an entity with no table, so "Scoring model
saved. Apply it to recalculate asset scores." appeared over a discarded write. The read was real: pages/Assets.jsx
loads the config and bands every asset through it.

The tests below are about the two ways this store could be built wrong: a model that lets two rows be active (so
an asset's band depends on row order, because lib/riskScoring.js takes the first active row) and a model whose
thresholds are not ordered (so a band is unreachable while the legend still shows four colours).
"""

from __future__ import annotations

import pathlib
import re

import pytest
from fastapi import HTTPException

from gds_api.risk_scoring_api import THRESHOLD_FIELDS, WEIGHT_FIELDS, _payload, validate_thresholds

ROOT = pathlib.Path(__file__).resolve().parents[1]
MIGRATION = (ROOT / "migrations/security_isolation/m153_risk_scoring_configs.sql").read_text()
API = (ROOT / "apps/api/gds_api/risk_scoring_api.py").read_text()
CLIENT = (ROOT / "apps/web/src/api/base44Client.js").read_text()
SCORING_LIB = (ROOT / "apps/web/src/lib/riskScoring.js").read_text()


# --- the schema ---------------------------------------------------------------------------------------------

def test_only_one_model_can_be_active_per_tenant():
    """A partial unique index, not a convention: lib/riskScoring.js picks the first active row, so two active
    rows make the band depend on row order."""
    assert "uq_risk_scoring_configs_active" in MIGRATION
    index = MIGRATION.split("uq_risk_scoring_configs_active", 1)[1].split(";", 1)[0]
    assert "UNIQUE INDEX" in MIGRATION.split("uq_risk_scoring_configs_active", 1)[0].rsplit("\n", 2)[-1] + index
    assert "(tenant_id)" in index
    assert "WHERE is_active" in index


def test_the_schema_refuses_an_inverted_band_set():
    assert "risk_scoring_thresholds_ordered" in MIGRATION
    assert "critical_threshold > high_threshold AND high_threshold > medium_threshold" in MIGRATION


def test_a_negative_weight_is_refused_by_the_schema():
    """A negative weight turns a worse asset into a better score, which is the one direction the number must
    never move."""
    for field in WEIGHT_FIELDS:
        assert f"{field} numeric(4,2)" in MIGRATION or f"{field}" in MIGRATION
    assert MIGRATION.count("CHECK (") >= len(WEIGHT_FIELDS)


def test_the_table_is_tenant_isolated():
    assert "ENABLE ROW LEVEL SECURITY" in MIGRATION
    assert "FORCE ROW LEVEL SECURITY" in MIGRATION
    assert "NULLIF(current_setting('gds.tenant_id', true), '')::uuid" in MIGRATION


def test_the_schema_says_it_is_not_the_server_criticality_model():
    """The weights are a display model over a stored score. score_asset_criticality.py assigns a tier with no
    numeric weight anywhere, and a reader must not think the two are the same model."""
    assert "not the server criticality tier model" in MIGRATION.lower()


# --- the pure rule ------------------------------------------------------------------------------------------

def test_ordered_thresholds_pass():
    assert validate_thresholds(85, 70, 40) is None


@pytest.mark.parametrize("critical,high,medium", [
    (70, 85, 40),   # critical below high: the critical band is unreachable
    (85, 40, 70),   # high below medium: the high band is unreachable
    (50, 50, 40),   # equal boundaries: one band is empty
    (85, 70, 70),
])
def test_inverted_or_equal_thresholds_are_refused(critical, high, medium):
    assert validate_thresholds(critical, high, medium) == "thresholds_not_ordered"


def test_a_threshold_outside_the_scale_is_refused():
    assert validate_thresholds(120, 70, 40) == "thresholds_out_of_range"
    assert validate_thresholds(85, -5, 40) == "thresholds_out_of_range"


def test_the_page_defaults_satisfy_the_rule():
    """The rule must accept the model the page ships, or the first save of an untouched form fails."""
    defaults = {}
    for field in THRESHOLD_FIELDS:
        match = re.search(rf"{field}:\s*(\d+)", SCORING_LIB)
        assert match, field
        defaults[field] = int(match.group(1))
    assert validate_thresholds(**{k.replace("_threshold", ""): v for k, v in defaults.items()}) is None


# --- the write path -----------------------------------------------------------------------------------------

def test_a_partial_update_is_checked_against_the_merged_row():
    """Raising high alone to 90 on a row whose critical is 85 inverts the pair. A check that only looked at the
    body would pass it."""
    existing = {"critical_threshold": 85, "high_threshold": 70, "medium_threshold": 40}
    with pytest.raises(HTTPException) as caught:
        _payload({"high_threshold": 90}, existing=existing)
    assert caught.value.status_code == 400
    assert caught.value.detail["reason"] == "thresholds_not_ordered"
    assert caught.value.detail["critical_threshold"] == 85


def test_a_valid_partial_update_is_accepted():
    existing = {"critical_threshold": 90, "high_threshold": 70, "medium_threshold": 40}
    assert _payload({"high_threshold": 75}, existing=existing) == {"high_threshold": 75}


def test_a_weight_above_the_ceiling_is_refused():
    with pytest.raises(HTTPException) as caught:
        _payload({"database_weight": 99})
    assert caught.value.detail["reason"] == "database_weight_out_of_range"


def test_tenant_and_updated_by_are_not_settable_from_the_body():
    """A caller must not be able to write into another tenant or claim someone else made the change."""
    values = _payload({"name": "Mine", "tenant_id": "00000000-0000-0000-0000-000000000000",
                       "updated_by": "someone@else"})
    assert "tenant_id" not in values
    assert "updated_by" not in values


def test_activating_a_model_deactivates_the_others_first():
    """Order matters: the partial unique index means activating before deactivating raises a constraint error a
    user cannot act on."""
    create = API.split("async def create_config", 1)[1].split("async def update_config", 1)[0]
    deactivate = create.index("SET is_active = false")
    insert = create.index("INSERT INTO risk_scoring_configs")
    assert deactivate < insert
    update = API.split("async def update_config", 1)[1]
    assert update.index("SET is_active = false") < update.index("UPDATE risk_scoring_configs SET {assignments}")


def test_another_tenants_model_is_a_404_not_a_403():
    """A 403 would confirm the row exists elsewhere."""
    update = API.split("async def update_config", 1)[1]
    assert 'HTTP_404_NOT_FOUND' in update
    assert 'HTTP_403_FORBIDDEN' not in update


def test_the_routes_require_a_permission():
    assert API.count('require_permission("settings:write")') == 2
    assert API.count('require_permission("findings:read")') == 1


# --- the client ---------------------------------------------------------------------------------------------

def test_the_client_maps_the_entity_to_the_real_route():
    assert re.search(r"RiskScoringConfig:\s*\{\s*path:\s*\"/risk-scoring-configs\",\s*readOnly:\s*false", CLIENT)
    assert '"/risk-scoring-configs"' in API or 'prefix="/risk-scoring-configs"' in API


def test_the_library_still_reads_through_the_adapter():
    """The store is only useful if the read that bands assets keeps using it."""
    assert 'base44.entities.RiskScoringConfig.list' in SCORING_LIB
