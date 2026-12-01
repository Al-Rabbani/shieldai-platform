"""Guards for the corrective action register (NIS2 Art.21.2.f.5).

The register exists to prove things reach a verified end. These guards pin the properties that make that meaningful,
and they pin the counting defect that made the first derivation report 96 actions when it had created 48.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "migrations/security_isolation/m119_corrective_actions.sql"
DERIVE = ROOT / "scripts/ops/derive_corrective_actions.py"
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
CRON = ROOT / "config/cron/root.crontab"
DEPLOY = ROOT / "scripts/ops/deploy.sh"


def test_closure_requires_a_verifier_a_method_evidence_and_a_timestamp():
    """A status flip is not a closure. The database itself must refuse an unverified closure."""
    sql = MIGRATION.read_text()
    check = sql[sql.index("corrective_actions_closure_needs_evidence"):]
    for field in ("verified_by", "verification_method", "verification_evidence", "verified_at"):
        assert field in check, f"the closure constraint does not require {field}"


def test_the_register_cannot_hold_two_actions_for_the_same_source():
    """Idempotence rests on this key: without it every daily run would duplicate the whole register."""
    sql = MIGRATION.read_text()
    assert "CONSTRAINT corrective_actions_unique UNIQUE (tenant_id, source_type, source_ref)" in sql


def test_escalation_never_touches_a_closed_or_accepted_action():
    src = DERIVE.read_text()
    escalation = src[src.index("WITH late AS"):src.index("SELECT count(*) FROM late")]
    assert "status IN ('open', 'in_progress')" in escalation, "escalation must not reopen or annotate closed actions"


def test_creation_is_measured_as_a_delta_not_as_returning_output():
    """The first run printed "96 created" for 48 rows: it counted the character "1" in psql output."""
    src = DERIVE.read_text()
    assert 'count("1")' not in src
    assert "count_actions() - before" in src
    assert "ON CONFLICT (tenant_id, source_type, source_ref) DO NOTHING" in src


def test_every_source_type_the_control_measures_is_actually_derived():
    """Coverage is measured against failing controls and mitigate risks, so the derivation must create both."""
    src = DERIVE.read_text()
    assert "'compliance_gap'" in src and "status = 'fail'" in src
    assert "'risk'" in src and "treatment = 'mitigate'" in src


def test_the_collector_row_has_the_eleven_fields_the_parser_expects():
    """A row that grows without its parser growing reads a real defect as zero, so the width is pinned."""
    src = ASSESS.read_text()
    body = src[src.index("def chk_corrective_actions"):]
    body = body[:body.index("\n\n\n")]
    defaults = re.search(r'",\s*"([0-9|]+)"\)', body)
    assert defaults, "the collector no longer carries a default row"
    width = len(defaults.group(1).split("|"))
    assert width == 11, f"the default row is {width} fields; the parser unpacks 11"
    assert '["0"] * 11' in body


def test_the_register_is_derived_daily_and_installed():
    assert "derive_corrective_actions.py" in CRON.read_text()
    assert "35 4 * * *" in CRON.read_text()
    assert "derive_corrective_actions.py" in DEPLOY.read_text()


def test_the_register_does_not_require_a_corrective_action_against_itself():
    """Found 1 Dec 2026: closing eight controls left one failing row - the corrective-action control itself - and the
    register asked itself for an action. Once tripped, it could never recover, because its own failure counted as a gap.
    The exclusion is by collector name, not control id, so it stays correct if the mapping moves."""
    src = (Path(__file__).resolve().parents[1] / "scripts/ops/assess_compliance.py").read_text()
    body = src[src.index("def chk_corrective_actions"):]
    body = body[:body.index("\n\ndef ")]
    assert "coalesce(a.collector, '') <> 'corrective_actions'" in body, \
        "the failing-control count must exclude the control this collector evidences"
