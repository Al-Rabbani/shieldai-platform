#!/usr/bin/env python3
"""Record whether the test environment passed on the commit that is actually deployed (ISO 27001 8.31).

A green badge on a branch proves nothing about the code that is running. This asks GitHub for the latest run of every
push-triggered workflow and checks whether it ran on the deployed commit and succeeded.

  python3 ci_status.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

RECORD = Path("/var/lib/gds-ci-status.json")
REPO = os.environ.get("GDS_GITHUB_REPO", "Al-Rabbani/shieldai-platform")
WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"
TIMEOUT = 20


def api(path: str) -> tuple[int, dict | list | None, str | None]:
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        return 0, None, "GITHUB_TOKEN is not set, so GitHub cannot be asked"
    request = urllib.request.Request(
        f"https://api.github.com{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "gds-os-ci-status"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.status, json.loads(response.read().decode()), None
    except urllib.error.HTTPError as exc:
        return exc.code, None, f"HTTP {exc.code}: {exc.reason}"
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return 0, None, f"{type(exc).__name__}: {exc}"


def deployed_sha() -> str:
    try:
        return subprocess.run(["git", "-C", str(WORKFLOWS.parents[1]), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=15).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return ""


def is_push_triggered(path: Path) -> bool:
    """Only a push to a BRANCH must have run on the pushed commit.

    Publishing workflows trigger on tags (safe-chain-v*, zen-v*, pypi-v*) and legitimately sit on older commits, so
    counting them would fail the control for a reason that has nothing to do with separation. This reads the push block
    rather than the whole file, because "push:" alone cannot tell a tag trigger from a branch trigger.
    """
    text = path.read_text(encoding="utf-8", errors="ignore")
    head = text.split("jobs:", 1)[0]
    lines = head.splitlines()
    for index, line in enumerate(lines):
        if line.strip() != "push:":
            continue
        indent = len(line) - len(line.lstrip())
        block = []
        for follow in lines[index + 1:]:
            if follow.strip() and (len(follow) - len(follow.lstrip())) <= indent:
                break
            block.append(follow)
        joined = "\n".join(block)
        if "branches:" in joined:
            return True
        if "tags:" in joined:
            return False
        return True                      # a bare `push:` fires on every branch push
    return False


def main() -> int:
    sha = deployed_sha()
    workflows, failing, pending, errors = [], [], [], []
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        if not is_push_triggered(path):
            continue
        status, payload, error = api(f"/repos/{REPO}/actions/workflows/{path.name}/runs?per_page=1")
        if status != 200 or not isinstance(payload, dict):
            errors.append({"workflow": path.name, "error": error})
            continue
        runs = payload.get("workflow_runs") or []
        if not runs:
            workflows.append({"workflow": path.name, "conclusion": None, "state": "never run", "sha": None})
            pending.append(path.name)
            continue
        run = runs[0]
        entry = {"workflow": path.name, "name": run.get("name"), "conclusion": run.get("conclusion"),
                 "state": run.get("status"), "sha": (run.get("head_sha") or "")[:40],
                 "url": run.get("html_url"), "created_at": run.get("created_at")}
        workflows.append(entry)
        if run.get("status") != "completed":
            pending.append(path.name)
        elif run.get("conclusion") != "success":
            failing.append(path.name)

    covered = bool(sha) and any((w.get("sha") or "") == sha for w in workflows)
    record = {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repo": REPO,
        "deployed_sha": sha,
        "deployed_sha_covered": covered,
        "workflows": workflows,
        "failing": failing,
        "pending": pending,
        "errors": errors,
    }
    RECORD.write_text(json.dumps(record, indent=2) + "\n")
    print(f"deployed {sha[:8]}: {len(workflows)} push-triggered workflow(s), "
          f"{len(failing)} failing, {len(pending)} pending, tested-on-this-commit={covered}")
    for w in workflows:
        print(f"  {str(w.get('conclusion') or w.get('state')):<12} {w['workflow']:<34} {(w.get('sha') or '-')[:8]}")
    for e in errors:
        print(f"  ERROR {e['workflow']}: {e['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
