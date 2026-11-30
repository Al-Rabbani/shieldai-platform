"""The release gate has to block on what a change introduces, and a record has to describe a real release.

Measured 30 Nov 2026 before this existed: deploy.sh ran a test suite and an HTTP smoke test and nothing else, and
nothing recorded what a release changed. These guards hold the blocking rules, the ordering inside deploy.sh, and the
difference between a verdict and a release.
"""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts/ops/release_gate.py"
DEPLOY = ROOT / "scripts/ops/deploy.sh"
DOC = ROOT / "docs/security/change-and-release-control.md"
ASSESS = ROOT / "scripts/ops/assess_compliance.py"

spec = importlib.util.spec_from_file_location("release_gate_guard", GATE)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def test_the_gate_is_wired_before_anything_is_installed():
    text = DEPLOY.read_text()
    gate_at = text.index("release_gate.py")
    assert gate_at < text.index("migrate.py"), "the security gate runs after migrations"
    assert gate_at < text.index("smoke()"), "the security gate runs after the smoke test"
    assert "--promote" in text, "no release is ever marked promoted"
    assert text.index("--promote") > text.index("if smoke"), "a release is marked promoted before smoke passes"


def test_a_change_is_classified_by_what_it_touches():
    assert gate.classify(["migrations/security_isolation/m113_release_records.sql"]) == "high"
    assert gate.classify(["apps/api/gds_api/auth.py"]) == "high"
    assert gate.classify(["config/nginx/gds-os"]) == "high"
    assert gate.classify(["tests/test_change_control.py", "docs/ops/production-env.md"]) == "low"
    # A change to a security policy is high risk even though it is only prose: the policy is what the register cites.
    assert gate.classify(["docs/security/change-and-release-control.md"]) == "high"
    assert gate.classify(["apps/api/gds_api/reports.py"]) == "medium"
    assert gate.classify([]) == "low"


def test_the_baseline_is_the_previous_release_not_this_one():
    """Re-running the gate on one release must not compare that release against itself and then block on it."""
    src = GATE.read_text()
    body = src.split("def baseline_criticals")[1].split("\ndef ")[0]
    assert "sha <> :'sha'" in body, "the baseline does not exclude the release under test"
    assert "criticals_seen" in body, "the baseline does not read the criticals the previous release carried"
    assert "return None" in body, "an absent baseline must be None, not an empty set"


def test_the_first_recorded_release_establishes_the_baseline():
    src = GATE.read_text()
    assert "first_record = baseline is None" in src
    assert "[] if first_record else sorted(current_criticals - baseline)" in src, \
        "the gate would block the first gated release on debt that predates it"


def test_the_gate_never_uses_psql_dash_c_for_parameters():
    """psql skips :'var' interpolation for -c, so a parameterised statement arrives with a literal placeholder."""
    src = GATE.read_text()
    assert '"-c", query' not in src, "a parameterised psql statement is being run with -c"
    assert '"-f", "-"' in src, "the statement is not fed on stdin"


def test_a_scanner_that_could_not_run_is_not_recorded_as_clean():
    src = GATE.read_text()
    for scanner in ("gitleaks", "semgrep", "trivy"):
        assert f'not installed' in src, f"{scanner} absence is not reported"
    assert 'blockers.append("no security scanner could run' in src, \
        "a release where every scanner failed would pass"


def test_the_document_covers_every_section_the_collector_requires():
    text = DOC.read_text()
    collector = ASSESS.read_text().split("def chk_change_control")[1].split("\ndef ")[0]
    required = re.findall(r'"(## [^"]+)"', collector)
    assert len(required) == 6, f"expected six required sections, found {required}"
    missing = [h for h in required if h not in text]
    assert not missing, f"the collector requires sections the document does not carry: {missing}"


def test_the_document_states_the_limits_of_the_gate():
    text = " ".join(DOC.read_text().lower().split())  # normalise wrapping: a claim split across lines still counts
    for claim in ("does not catch a logic flaw", "no override flag", "does not prove a second person read it"):
        assert claim in text, f"the change control does not state: {claim}"


def test_a_verdict_is_not_a_release():
    """The record separates the gate's verdict from the deploy that actually happened."""
    migration = (ROOT / "migrations/security_isolation/m113_release_records.sql").read_text()
    assert re.search(r"promoted\s+boolean NOT NULL DEFAULT false", migration), \
        "a record starts out as not a release"
    assert "promoted_at = now()" in GATE.read_text()
    collector = ASSESS.read_text().split("def chk_change_control")[1].split("\ndef ")[0]
    assert "record_sha != deployed" in collector, "the collector does not tie the record to the running code"
