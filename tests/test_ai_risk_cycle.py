"""Guards for the AI risk cycle and the AI RMF measurement block.

MEASURE-3.1 and MEASURE-4.1 are the two AI controls most easily faked: a snapshot table can be filled with rows that
describe nothing, and an evaluation can say "no findings" and pass. These guards keep both honest, and they keep the
derivation derived - a risk register typed by hand stops describing the estate the moment the estate changes.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CYCLE = (ROOT / "scripts/ops/ai_risk_cycle.py").read_text()
_spec = importlib.util.spec_from_file_location(
    "assess_compliance", ROOT / "scripts/ops" / "assess_compliance.py")
assess = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(assess)


def test_risks_are_derived_from_the_estate_not_typed():
    """Every risk must come from a condition read out of the database."""
    for condition in ("ai_models", "approved", "dpia_ref", "human_oversight", "ai_invocations"):
        assert condition in CYCLE, f"the cycle no longer derives from {condition}"
    assert "risk_ref = risk_ref(" in CYCLE or "r[\"risk_ref\"] = risk_ref(" in CYCLE, \
        "risks must be keyed on a hash so a re-run updates rather than duplicates"


def test_the_cycle_never_decides_a_treatment():
    """The platform scores and describes. Choosing a treatment is the owner's decision."""
    assert "treatment" not in CYCLE.split("INSERT INTO ai_risk_register")[1].split("ON CONFLICT")[0], \
        "the risk insert must not set treatment"
    assert "undecided" in (ROOT / "migrations/security_isolation/m124_ai_risk.sql").read_text(), \
        "the column default must remain undecided"


def test_a_resolved_condition_closes_its_risk():
    """A register that only ever adds is a log, not a risk register."""
    assert "status = 'closed'" in CYCLE
    assert "risk_ref NOT IN" in CYCLE, "risks whose condition has gone must be closed, not left open"


def test_no_snapshot_is_dated_in_the_future():
    """Found 1 Dec 2026: the first snapshot was stamped 23:59 the same day, claiming a measurement that had not
    happened yet. A future timestamp also made the age check read -23 hours and pass for the wrong reason."""
    assert "interval '23 hours" not in CYCLE, "a snapshot must never be dated ahead of now"
    assert "date_trunc('hour', now())" in CYCLE


def test_a_risk_with_no_owner_or_score_fails_the_control():
    for verdict in ("return bad(", "return ok(", "return unknown("):
        assert verdict in importlib.import_module("inspect").getsource(assess.chk_ai_risk_over_time)
    src = importlib.import_module("inspect").getsource(assess.chk_ai_risk_over_time)
    assert "unscored > 0" in src and "unowned > 0" in src
    assert "newest_risks != open_risks" in src, \
        "the newest snapshot must still describe the register, or the series is stale"


def test_one_reading_is_not_a_trend():
    src = importlib.import_module("inspect").getsource(assess.chk_ai_risk_over_time)
    assert "snapshots < 2 or days < 2" in src, "a single snapshot must never pass as tracking over time"


def test_an_evaluation_with_no_findings_fails():
    src = importlib.import_module("inspect").getsource(assess.chk_ai_evaluation_recorded)
    assert "with_findings == 0" in src, "an evaluation that found nothing did not look"
    assert "evaluated_risks != current_open" in src, "a stale evaluation must not pass"


def test_a_record_whose_document_is_missing_fails():
    """The same defect as a control mapping pointing at a control that does not exist: a record citing a document
    nobody wrote reads as evidence and is not."""
    for name in ("chk_gov_ai_risk_process", "chk_gov_ai_resourcing", "chk_gov_ai_benefit_cost",
                 "chk_gov_ai_privacy_assessment"):
        src = importlib.import_module("inspect").getsource(getattr(assess, name))
        assert "does not exist on disk" in src, f"{name} does not check that its document exists"


def test_every_ai_rmf_collector_is_registered_and_can_fail():
    for name in ("ai_risk_over_time", "ai_evaluation_recorded", "gov_ai_risk_process", "gov_ai_resourcing",
                 "gov_ai_benefit_cost", "gov_ai_privacy_assessment"):
        assert name in assess.COLLECTORS, f"{name} is not registered"
        src = importlib.import_module("inspect").getsource(assess.COLLECTORS[name])
        assert "return bad(" in src and "return ok(" in src, f"{name} cannot return both outcomes"
