"""Guards the merge gate itself, which had been red for 318 consecutive runs.

MEASURED 30 Nov 2026: .github/workflows/gds-pytest.yml installs apps/api/requirements.txt from plain
PyPI. One pin, torch==2.14.1+cpu, carries a PEP 440 LOCAL version (+cpu) that only resolves from
https://download.pytorch.org/whl/cpu, so `pip install` exited 1 at the Install dependencies step and the
suite step was SKIPPED. Every push for 318 runs reported failure without a single test executing: a gate
that looks present, a badge that is red and ignored, and no merge ever actually checked. torch was also
imported nowhere in the codebase - the only reference is /ai/ml/status probing whether it is installed.

These assertions fail the build if that class of silent death returns.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "gds-pytest.yml"
REQUIREMENTS = ROOT / "apps" / "api" / "requirements.txt"


def _workflow_text() -> str:
    assert WORKFLOW.is_file(), "the pytest workflow is the merge gate; it must exist"
    return WORKFLOW.read_text(encoding="utf-8")


def test_the_gate_actually_runs_the_suite() -> None:
    text = _workflow_text()
    assert "pytest tests" in text, "the workflow must run the suite, not only install dependencies"
    assert "Install dependencies" in text


def test_no_pin_needs_an_extra_index_the_workflow_does_not_configure() -> None:
    """A local-version pin (+cpu, +cu121) resolves only from the project's own index."""
    text = _workflow_text()
    local_pins = [
        line.strip()
        for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines()
        if re.match(r"^[A-Za-z0-9_.\-]+==[^\s]*\+[A-Za-z0-9.]+", line.strip())
    ]
    if not local_pins:
        return
    assert "--extra-index-url" in text or "--index-url" in text, (
        "requirements pins a local version "
        f"({local_pins}) but the workflow configures no extra index, so pip will exit 1 and the "
        "suite step will be skipped while the gate reports failure"
    )


def test_torch_is_not_a_dependency_nobody_imports() -> None:
    """torch was 200 MB of unused supply-chain surface and the direct cause of the dead gate."""
    requirements = REQUIREMENTS.read_text(encoding="utf-8")
    if "torch==" not in requirements:
        return
    offenders = [
        p
        for p in list((ROOT / "apps" / "api" / "gds_api").rglob("*.py")) + list((ROOT / "tests").rglob("*.py"))
        if re.search(r"^\s*(import torch|from torch)", p.read_text(encoding="utf-8", errors="replace"), re.M)
    ]
    assert offenders, "torch is pinned but never imported; drop the pin rather than shipping 200 MB"


def test_deploy_refuses_a_manifest_that_drifted_from_reality() -> None:
    """mcp 1.30.0 vs 1.23.3 and PyJWT 2.15.1 vs 2.13.0 broke clean installs while the host stayed
    healthy, so a rebuild or recovery would have failed for a reason invisible from the running system."""
    script = ROOT / "scripts" / "ops" / "check_requirements_drift.py"
    assert script.is_file(), "the drift checker is the gate that keeps the manifest honest"
    body = script.read_text(encoding="utf-8")
    assert "importlib.metadata" in body, "drift must be measured against installed distributions"
    assert "return 1" in body, "drift must be a failure, not a warning"

    deploy = (ROOT / "scripts" / "ops" / "deploy.sh").read_text(encoding="utf-8")
    assert "check_requirements_drift.py" in deploy, "deploy must run the drift check"
