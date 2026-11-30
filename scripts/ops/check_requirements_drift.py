#!/opt/gds-os/apps/api/venv/bin/python
"""Fail when apps/api/requirements.txt stops describing what is actually installed.

WHY THIS EXISTS: measured 30 Nov 2026, the merge gate in .github/workflows/gds-pytest.yml had reported
failure for 318 consecutive runs without executing a single test. Two of the causes were manifest drift:
mcp was pinned 1.30.0 while the venv ran 1.23.3, and PyJWT was pinned 2.15.1 while the venv ran 2.13.0.
semgrep==1.172.0 hard-pins both, so `pip install -r requirements.txt` could never resolve on a clean
machine even though the running host was healthy. A manifest that no longer matches reality means a
rebuild, a disaster recovery, or a CI run all fail for reasons nobody can see from the running system.

Exit 0 when every pin matches an installed version. Exit 1 listing the drift.
"""

from __future__ import annotations

import importlib.metadata as md
import re
import sys
from pathlib import Path

REQ = Path("/opt/gds-os/apps/api/requirements.txt")
PIN = re.compile(r"^([A-Za-z0-9_.\-]+)==([^\s;#]+)")


def main() -> int:
    drift: list[str] = []
    missing: list[str] = []
    checked = 0
    for raw in REQ.read_text(encoding="utf-8").splitlines():
        m = PIN.match(raw.strip())
        if not m:
            continue
        name, want = m.group(1), m.group(2)
        checked += 1
        try:
            have = md.version(name)
        except md.PackageNotFoundError:
            missing.append(f"{name} (pinned {want}, not installed)")
            continue
        if have != want:
            drift.append(f"{name}: manifest {want} vs installed {have}")

    if not drift and not missing:
        print(f"requirements manifest matches the installed venv ({checked} pins)")
        return 0
    print(f"DRIFT: {len(drift)} mismatched, {len(missing)} not installed, of {checked} pins")
    for line in (drift + missing)[:40]:
        print(f"  {line}")
    print("Fix the manifest to describe what runs, or install what the manifest says.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
