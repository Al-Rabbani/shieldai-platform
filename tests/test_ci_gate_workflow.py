"""Guards for the CI security gate after the external verdict service was removed.

The gate used to ask a third-party service for a verdict and failed every run because that service had never scanned the
commit. Replacing it with the platform's own scanners is only an improvement if the replacement actually blocks: a
workflow that runs scanners and ignores their exit codes is a green badge over an unmeasured repository.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/gdsa-radar-security-gate.yml"
IGNORE = ROOT / ".trivyignore"


def _workflow():
    return WORKFLOW.read_text()


def _commands():
    """Only the executable lines, with backslash continuations joined and comments removed.

    Reading the whole file made a test fail on the comment that explains WHY the external service was dropped, and a
    line-continuation put trivy's --exit-code on a line the test never looked at.
    """
    text = WORKFLOW.read_text()
    joined, buffer = [], ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            buffer += stripped[:-1].rstrip() + " "
            continue
        joined.append(buffer + stripped)
        buffer = ""
    if buffer:
        joined.append(buffer)
    return joined


def test_the_gate_no_longer_depends_on_the_external_verdict_service():
    """It answered every run with no assessment; keeping the call would keep the gate permanently red."""
    executable = "\n".join(_commands())
    assert "security_gate_client.py gate" not in executable, \
        "the workflow still asks the external service for a verdict"
    assert "SHIELDAI_GATE_URL" not in executable, "the workflow still references the retired gate endpoint"


def test_the_gate_runs_the_platforms_own_scanners():
    text = _workflow()
    for scanner in ("gitleaks detect", "semgrep --config=p/python", "trivy fs"):
        assert scanner in text, f"the gate does not run {scanner}"


def test_every_scanner_actually_blocks():
    """A scanner whose exit code is ignored turns a finding into a passing build."""
    commands = _commands()
    for needle, flag, label in (
        ("gitleaks detect", "--exit-code 1", "gitleaks"),
        ("semgrep --config=p/python", "--error", "semgrep"),
        ("trivy fs", "--exit-code 1", "trivy"),
    ):
        lines = [ln for ln in commands if needle in ln]
        assert lines, f"the gate does not run {label}"
        assert any(flag in ln for ln in lines), f"{label} does not fail the build"


def test_the_scripts_fail_fast_so_a_missing_binary_cannot_pass():
    """Without set -e a failed install leaves the next step running a command that is not there."""
    text = _workflow()
    assert text.count("set -euo pipefail") >= 3, "a scanner step could continue after a failure"


def test_secret_scanning_is_scoped_to_this_change():
    """Scanning all history would block today's change on a secret that was rotated months ago."""
    text = _workflow()
    assert "--log-opts" in text, "gitleaks scans all history rather than the commit range"


def test_static_analysis_uses_a_baseline_so_existing_debt_does_not_block():
    """The platform's own code carries pre-existing SQL-construction findings; a gate that fails on those every time
    is a gate everyone learns to ignore."""
    text = _workflow()
    assert "--baseline-commit" in text


def test_every_suppressed_vulnerability_states_a_reason():
    """An entry with no reason is a hidden critical, which is worse than a failing build."""
    lines = IGNORE.read_text().splitlines()
    pending_reason = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#") and len(stripped) > 20:
            pending_reason = True
        elif stripped and not stripped.startswith("#"):
            assert pending_reason, f"{stripped} is suppressed with no stated reason above it"
            assert re.match(r"^(CVE-\d{4}-\d+|GHSA-)", stripped), f"{stripped} is not an advisory identifier"
            pending_reason = False


def test_the_ignore_file_does_not_hide_the_known_pyjwt_critical_from_the_release_gate():
    """The CI exception must not become a platform-wide suppression: the host release gate still records it."""
    text = IGNORE.read_text()
    assert "CVE-2026-102268" in text
    assert "release gate" in text.lower(), "the exception must state where the vulnerability is still tracked"
    release_gate = (ROOT / "scripts/ops/release_gate.py").read_text()
    assert ".trivyignore" not in release_gate, \
        "the release gate must not inherit the CI ignore file; it records the critical instead"
