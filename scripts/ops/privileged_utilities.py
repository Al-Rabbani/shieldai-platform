#!/usr/bin/env python3
"""Inventory the host's privileged utilities so a change to them is noticed (ISO 27001 8.18).

A setuid binary is a privilege boundary written into the filesystem. Forty-two of them on a host is normal; a
FORTY-THIRD appearing without anyone noticing is how a host is kept after an intrusion. So this records the set, its
digest and its sudo surface, and compares against an accepted baseline.

The baseline is established once and then only moves when a person accepts the change:

  python3 privileged_utilities.py                    # measure and compare
  python3 privileged_utilities.py --accept-baseline  # adopt the current set as the baseline (a decision, not a default)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

RECORD = Path("/var/lib/gds-privileged-utilities.json")
BASELINE = Path("/var/lib/gds-privileged-utilities.baseline.json")
SUDOERS = ["/etc/sudoers", "/etc/sudoers.d"]


def find_mode(flag: str) -> list[str]:
    """find with -perm, not a python walk: the kernel's own answer, and it crosses mount boundaries the same way."""
    out = subprocess.run(
        ["find", "/", "-xdev", "-type", "f", "-perm", flag, "-printf", "%m %p\n"],
        capture_output=True, text=True,
    )
    paths = []
    for line in out.stdout.splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2:
            paths.append({"mode": parts[0], "path": parts[1]})
    return sorted(paths, key=lambda p: p["path"])


def sudo_surface() -> dict:
    nopasswd, entries = [], 0
    for target in SUDOERS:
        path = Path(target)
        files = sorted(path.rglob("*")) if path.is_dir() else ([path] if path.exists() else [])
        for f in files:
            if not f.is_file() or f.name.endswith("~"):
                continue
            try:
                text = f.read_text(errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                entries += 1
                if "NOPASSWD" in stripped:
                    nopasswd.append({"file": str(f), "line": stripped[:200]})
    members = []
    try:
        import grp
        members = sorted(grp.getgrnam("sudo").gr_mem)
    except (KeyError, ImportError):
        pass
    return {"entries": entries, "nopasswd": nopasswd, "sudo_group_members": members}


def digest(paths: list[dict]) -> str:
    canonical = json.dumps([p["path"] for p in paths], separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--accept-baseline", action="store_true")
    args = ap.parse_args()

    setuid = find_mode("-4000")
    setgid = find_mode("-2000")
    sudo = sudo_surface()
    current_digest = digest(setuid)

    baseline = {}
    if BASELINE.exists():
        try:
            baseline = json.loads(BASELINE.read_text())
        except ValueError:
            baseline = {}

    if args.accept_baseline or not baseline:
        baseline = {
            "established_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "digest": current_digest,
            "paths": [p["path"] for p in setuid],
            "sudo_nopasswd": len(sudo["nopasswd"]),
            "accepted_by": "privileged_utilities.py --accept-baseline" if args.accept_baseline
                           else "first run (baseline did not exist)",
        }
        BASELINE.write_text(json.dumps(baseline, indent=2) + "\n")
        print(f"baseline established: {len(setuid)} setuid binaries, digest {current_digest[:12]}")

    known = set(baseline.get("paths", []))
    live = {p["path"] for p in setuid}
    added = sorted(live - known)
    removed = sorted(known - live)

    record = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "setuid_count": len(setuid),
        "setgid_count": len(setgid),
        "digest": current_digest,
        "baseline_digest": baseline.get("digest"),
        "baseline_established_at": baseline.get("established_at"),
        "added": added,
        "removed": removed,
        "sudo_entries": sudo["entries"],
        "sudo_nopasswd": sudo["nopasswd"],
        "sudo_group_members": sudo["sudo_group_members"],
        "setuid": setuid,
    }
    RECORD.write_text(json.dumps(record, indent=2) + "\n")
    print(f"setuid {len(setuid)} (added {len(added)}, removed {len(removed)}), setgid {len(setgid)}, "
          f"sudoers {sudo['entries']} entries / {len(sudo['nopasswd'])} NOPASSWD, "
          f"sudo group {len(sudo['sudo_group_members'])}")
    for path in added:
        print(f"  ! NEW setuid binary: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
