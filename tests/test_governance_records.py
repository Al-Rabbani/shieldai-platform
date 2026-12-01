"""Guards for the governance record register.

Forty-seven controls were unevidenced because the decision or record they ask for was held nowhere. A table of decisions
is a good answer to that, and it is also the easiest place in this codebase to fabricate evidence: a row saying "training
delivered" closes a control and proves nothing. These guards keep the register a record of decisions and stop it being
used for events that have not happened.
"""
import re
from pathlib import Path
import importlib.util

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
SEED = ROOT / "migrations/security_isolation/m123_governance_records.sql"
MINUTES = ROOT / "docs/security/governance/2026-12-governance-review.md"


def _module():
    spec = importlib.util.spec_from_file_location("assess_gov_guard", ASSESS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_record_with_no_named_decider_fails():
    module = _module()
    result = module.chk_gov_ict_mandate("1|0|1|1|1|1")
    assert result["verdict"] == "fail"
    assert "name no decider" in result["detail"]


def test_a_record_with_no_stated_basis_fails():
    module = _module()
    result = module.chk_gov_framework_approval("1|1|0|1|1|1")
    assert result["verdict"] == "fail"
    assert "state no basis" in result["detail"]


def test_a_label_is_not_a_decision():
    """A one-line row that says 'approved' is a label. The collector requires substance."""
    module = _module()
    result = module.chk_gov_accountable_owner("1|1|1|0|1|1")
    assert result["verdict"] == "fail"
    assert "too short to be a decision" in result["detail"]


def test_a_record_past_its_review_date_fails():
    module = _module()
    result = module.chk_gov_security_function("1|1|1|1|0|1")
    assert result["verdict"] == "fail"
    assert "past it" in result["detail"]


def test_no_record_at_all_is_unknown_not_pass():
    """An empty register must not read as compliant."""
    module = _module()
    result = module.chk_gov_crisis_roles("0|0|0|0|0|0")
    assert result["verdict"] == "not_tested"
    assert "no" in result["detail"]


def test_the_review_requires_the_minutes_behind_it():
    """A review record with no document is a claim that a meeting happened."""
    module = _module()
    result = module.chk_gov_review("1|1|1|1|1|0")
    assert result["verdict"] == "fail"
    assert "supporting document" in result["detail"]


def test_the_register_is_not_used_to_record_events_that_have_not_happened():
    """This table holds decisions. Training, awareness delivery, a social-engineering exercise and a penetration test
    report are EVENTS: recording them before they occur would fabricate the evidence the control is asking for."""
    sql = SEED.read_text()
    forbidden = ("training", "awareness", "social_engineering", "pentest_report", "penetration_test_report",
                 "exercise_result", "drill")
    seeded_types = re.findall(r"^\s*\('([a-z_]+)', '", sql, re.M)
    assert seeded_types, "no record types found in the seed"
    offenders = [t for t in seeded_types if any(f in t for f in forbidden)]
    assert not offenders, f"the register is being used to record events: {offenders}"


def test_every_seeded_decision_cites_the_owners_instruction():
    """A decision recorded by the platform on the owner's behalf must say whose instruction authorised it."""
    sql = SEED.read_text()
    bases = re.findall(r"'(Owner instruction of 1 December 2026[^']*)'", sql)
    seeded_types = re.findall(r"^\s*\('([a-z_]+)', '", sql, re.M)
    assert len(bases) == len(seeded_types), \
        f"{len(seeded_types)} records seeded but only {len(bases)} cite the owner's instruction"


def test_the_review_minutes_cite_the_measured_position():
    """Minutes that recite no figures cannot show what was reviewed."""
    text = MINUTES.read_text()
    for figure in ("239", "47", "48", "615"):
        assert figure in text, f"the minutes do not cite the measured figure {figure}"
    assert "not evidenced" in text.lower()
