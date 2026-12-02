"""The release gate must never compare a release against itself.

Measured 2 Dec 2026: the SLO port changed 6 files and the gate blocked it on "12 secret(s) in the release diff".
The twelve findings are real, and none of them are in those six files: they sit elsewhere in the repository and
predate the release by weeks. The cause was the base resolver returning the sha being gated, which made
base == head, which made the secret step fall back to --no-git and scan the whole working tree instead of the
change. Scanned directly, the range 23bae45..3c843f0 returns zero findings.

The same self-reference had already been fixed for the trivy baseline. This guard pins the secret baseline too,
because the failure is invisible from the outside: a blocked release looks like a real secret problem, and the
temptation is to allowlist twelve unrelated strings rather than notice the range is wrong.
"""

from __future__ import annotations

import ast
from pathlib import Path

GATE = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "release_gate.py"


def _source() -> str:
    return GATE.read_text()


def _function(name: str) -> str:
    src = _source()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(src, node) or ""
    raise AssertionError(f"{name} not found in release_gate.py")


def test_previous_release_excludes_the_sha_under_test():
    body = _function("previous_release")
    assert "sha <> :'sha'" in body, (
        "previous_release must exclude the sha being gated, or base resolves to that same sha, base == head, and "
        "the secret step scans the whole working tree instead of the change"
    )
    assert "current_sha" in body, "previous_release must take the sha under test so it can exclude it"


def test_previous_release_is_called_with_the_head_sha():
    body = _function("run_gate") if "def run_gate" in _source() else _source()
    assert "previous_release(tenant, head)" in body, (
        "the gate must pass the head sha to previous_release; calling it without one re-introduces the self-compare"
    )


def test_secret_step_falls_back_to_no_git_only_without_a_base():
    """--no-git is a legitimate fallback for a first release, never a silent widening of the scan."""
    body = _function("secret_scan") if "def secret_scan" in _source() else _source()
    assert "--no-git" in body
    assert "base and base != head" in body, (
        "the no-git fallback must stay conditional on a usable base, so a resolved base always scopes the scan"
    )
