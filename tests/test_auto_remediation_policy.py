"""The auto-remediation policy: eleven switches that saved nothing and drew themselves ON.

pages/settings/AutoRemediationPage.jsx wrote AutoRemediationPolicy through an entity with no table, and rendered
each type as enabled through `policyFor(t)?.is_enabled !== false`. For a control that lets software change the
estate without a person asking, absence must read OFF. These tests pin the default, the closed asset vocabulary,
and the fact that the only unasked-for path consults the gate before it does anything.
"""

from __future__ import annotations

import pathlib
import re

import pytest

from gds_api.remediation_policy import (
    ASSET_TYPES,
    evaluate_auto_remediation,
    normalise_asset_type,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
MIGRATION = ROOT / "migrations/security_isolation/m154_auto_remediation_policies.sql"
API = ROOT / "apps/api/gds_api/auto_remediation_api.py"
REMEDIATION = ROOT / "apps/api/gds_api/remediation.py"
PAGE = ROOT / "apps/web/src/pages/settings/AutoRemediationPage.jsx"


def _migration() -> str:
    return MIGRATION.read_text(encoding="utf-8")


# --- the decision -----------------------------------------------------------------------------


def test_no_policy_row_is_disabled_not_enabled():
    """The defect in one line: absence used to read as permission."""
    decision = evaluate_auto_remediation([], "database")
    assert decision.allowed is False
    assert decision.verdict == "not_configured"
    assert "absence is not consent" in decision.reason


def test_a_row_that_is_off_refuses():
    decision = evaluate_auto_remediation([{"asset_type": "database", "is_enabled": False}], "database")
    assert decision.allowed is False
    assert decision.verdict == "disabled"


def test_a_row_that_is_on_allows():
    decision = evaluate_auto_remediation([{"asset_type": "database", "is_enabled": True}], "database")
    assert decision.allowed is True
    assert decision.verdict == "enabled"


def test_a_policy_for_another_type_does_not_authorise_this_one():
    decision = evaluate_auto_remediation([{"asset_type": "container", "is_enabled": True}], "database")
    assert decision.allowed is False
    assert decision.verdict == "not_configured"


def test_truthy_is_not_true():
    """A JSON body can carry the string "false" or the number 1. Only a real boolean true is consent."""
    for value in ("true", "yes", 1, "false"):
        decision = evaluate_auto_remediation([{"asset_type": "database", "is_enabled": value}], "database")
        assert decision.allowed is False, value


def test_an_unknown_asset_type_fails_closed():
    """Case and padding are normalised because "Database" and " database " name the same type. A near-miss, a
    plural or an empty value is not a type at all, and a policy for the type we guessed would be a guess."""
    for value in (None, "", "databases", "databse", "cloud_account", "unknown"):
        decision = evaluate_auto_remediation(
            [{"asset_type": "database", "is_enabled": True}], value
        )
        assert decision.allowed is False, value
        assert decision.verdict == "asset_type_unknown"


def test_case_and_padding_on_the_input_still_name_the_same_type():
    for value in ("Database", " database ", "DATABASE"):
        decision = evaluate_auto_remediation([{"asset_type": "database", "is_enabled": True}], value)
        assert decision.allowed is True, value


def test_matching_is_case_and_space_insensitive_on_the_row_side():
    decision = evaluate_auto_remediation([{"asset_type": " Database ", "is_enabled": True}], "database")
    assert decision.allowed is True


def test_the_vocabulary_is_the_eleven_the_page_offers():
    page = PAGE.read_text(encoding="utf-8")
    offered = set(re.findall(r'key: "([a-z_]+)"', page))
    assert offered == set(ASSET_TYPES)
    assert len(ASSET_TYPES) == 11


def test_normalise_never_guesses_a_nearest_type():
    assert normalise_asset_type("databse") is None
    assert normalise_asset_type("  Compute ") == "compute"


# --- the schema -------------------------------------------------------------------------------


def test_the_column_default_is_false():
    sql = _migration()
    assert re.search(r"is_enabled\s+boolean\s+NOT NULL\s+DEFAULT\s+false", sql, re.I), (
        "a schema default of true would make an inserted row consent by accident"
    )


def test_one_row_per_tenant_and_type():
    sql = _migration()
    assert "UNIQUE (tenant_id, asset_type)" in sql


def test_the_asset_type_check_lists_the_same_eleven():
    sql = _migration()
    body = re.search(r"asset_type\s+text NOT NULL CHECK \(asset_type IN \((.*?)\)\)", sql, re.S)
    assert body, "the CHECK on asset_type is what stops a row for a type no finding can carry"
    listed = set(re.findall(r"'([a-z_]+)'", body.group(1)))
    assert listed == set(ASSET_TYPES)


def test_the_table_is_force_rls_with_the_nullif_policy():
    sql = _migration()
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "NULLIF(current_setting('gds.tenant_id', true), '')::uuid" in sql


# --- the wiring -------------------------------------------------------------------------------


def test_the_unasked_path_consults_the_gate_before_planning():
    """generate_remediation_plan must not be reached before the policy decision, and a failed read must refuse."""
    source = REMEDIATION.read_text(encoding="utf-8")
    body = source[source.index("async def auto_remediate_finding"):]
    body = body[: body.index("async def ", 10)] if "async def " in body[10:] else body
    gate = body.index("decide_for_tenant")
    plan = body.index("generate_remediation_plan")
    assert gate < plan, "the policy gate must come before any plan is generated"
    assert "except Exception" in body[gate - 200:gate + 600]
    assert "return False" in body[body.index("if not decision.allowed"):body.index("if not decision.allowed") + 400]


def test_the_api_never_defaults_a_create_to_enabled():
    source = API.read_text(encoding="utf-8")
    assert 'values.setdefault("is_enabled", False)' in source
    assert "is_enabled_must_be_boolean" in source


def test_the_page_does_not_treat_absence_as_enabled():
    page = PAGE.read_text(encoding="utf-8")
    assert "is_enabled === true" in page
    assert "is_enabled !== false" not in page


def test_the_page_does_not_claim_automation_that_does_not_exist():
    page = PAGE.read_text(encoding="utf-8")
    assert "auto-patching low-risk findings" not in page
    assert "patched automatically only on the asset types" not in page
