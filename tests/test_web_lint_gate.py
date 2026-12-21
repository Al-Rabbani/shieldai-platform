"""A lint config that is never run is decorative, and the one rule that mattered was off.

On 21 Dec a page rendered <BoardReportDetail /> without importing it. `vite build` succeeded, the bundle
shipped, and the panel would have thrown ReferenceError the first time a reader expanded it. Only the
import-graph guard noticed, and only because the component lived in its own file.

Two fixes, both guarded here:
  * eslint.config.js carries react/jsx-no-undef, so a component that does not exist fails at lint time;
  * deploy.sh runs `npm run lint` before the build, so the rule is actually consulted.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "apps" / "web"
CONFIG = WEB / "eslint.config.js"
DEPLOY = REPO / "scripts" / "ops" / "deploy.sh"


def test_the_undefined_component_rule_is_enabled():
    config = CONFIG.read_text(encoding="utf-8")
    assert re.search(r'"react/jsx-no-undef":\s*"error"', config), (
        "without jsx-no-undef a page can render a component that does not exist and still build")


def test_the_lint_script_exists_and_covers_the_tree():
    scripts = json.loads((WEB / "package.json").read_text(encoding="utf-8"))["scripts"]
    assert "lint" in scripts, "there is no lint script to run"
    assert scripts["lint"].startswith("eslint"), scripts["lint"]
    assert "--quiet" in scripts["lint"], "warnings should not block a deploy; errors must"


def test_the_deploy_runs_lint_before_the_build():
    deploy = DEPLOY.read_text(encoding="utf-8")
    assert "npm run lint" in deploy, "the release gate never consults the linter"
    lint_at = deploy.index("npm run lint")
    build_at = deploy.index("npm run build")
    assert lint_at < build_at, "lint must fail the release before a broken bundle is built"
    # A gate that does not stop the deploy is a log line.
    block = deploy[lint_at:build_at]
    assert "exit 17" in block, "the lint failure does not abort the deploy"
    assert "fail " in block


def test_the_gate_does_not_reuse_another_exit_code():
    """Deploy exit codes are read by whoever is watching; a duplicate makes the log ambiguous."""
    deploy = DEPLOY.read_text(encoding="utf-8")
    codes = re.findall(r"^\s*exit (\d+)\s*$", deploy, re.M)
    dupes = {c for c in codes if codes.count(c) > 1}
    assert "17" not in dupes, f"exit 17 is used more than once: {sorted(dupes)}"
