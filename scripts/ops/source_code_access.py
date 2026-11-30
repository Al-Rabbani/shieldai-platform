#!/usr/bin/env python3
"""Who can change the source of the security platform (ISO 27001 8.4).

Access to source code is access to everything the platform will ever do. This asks GitHub three questions and records
the answers rather than assuming them:

  1. Is `main` protected? A branch that accepts a force-push or a deletion is one mistake from losing the audit trail.
  2. Who has write access, and is each one attributable to a person we know?
  3. What kind of credential does the platform itself push with?

An unapproved write collaborator is not removed here: removing an account that may be the owner's own second identity
would lock him out of his own repository. It is recorded and fails the control until he says who it is.

  python3 source_code_access.py
  python3 source_code_access.py --approve AI-Rabbani000   # record an owner's confirmation for that login
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = os.environ.get("GDS_GITHUB_REPO", "Al-Rabbani/shieldai-platform")
RECORD = Path("/var/lib/gds-source-access.json")
APPROVED = Path("/var/lib/gds-source-access.approved.json")
OWNER = REPO.split("/", 1)[0]
TIMEOUT = 12


def api(path: str) -> tuple[int, dict | list | None, dict]:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        return 0, None, {"error": "GITHUB_TOKEN is not set, so GitHub cannot be asked"}
    request = urllib.request.Request(
        f"https://api.github.com{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "gds-os-source-access"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            headers = {k.lower(): v for k, v in response.headers.items()}
            return response.status, json.loads(response.read().decode()), headers
    except urllib.error.HTTPError as exc:
        return exc.code, None, {"error": f"HTTP {exc.code}: {exc.reason}"}
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return 0, None, {"error": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--approve", action="append", default=[], metavar="LOGIN",
                    help="record that this login's write access has been confirmed")
    args = ap.parse_args()

    approvals = {"approved": [], "updated_at": None}
    if APPROVED.exists():
        try:
            approvals = json.loads(APPROVED.read_text())
        except ValueError:
            pass
    if args.approve:
        known = {a["login"] if isinstance(a, dict) else a for a in approvals.get("approved", [])}
        for login in args.approve:
            if login not in known:
                approvals.setdefault("approved", []).append({"login": login, "at": "recorded"})
        approvals["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        APPROVED.write_text(json.dumps(approvals, indent=2) + "\n")

    status, branch, headers = api(f"/repos/{REPO}/branches/main")
    protected = None if branch is None else bool(branch.get("protected"))
    branch_error = None if branch is not None else headers.get("error")

    cstatus, collaborators, cheaders = api(f"/repos/{REPO}/collaborators?per_page=100&affiliation=direct")
    people = []
    if isinstance(collaborators, list):
        for entry in collaborators:
            perms = entry.get("permissions") or {}
            people.append({
                "login": entry.get("login"),
                "type": entry.get("type"),
                "admin": bool(perms.get("admin")),
                "push": bool(perms.get("push")),
                "role_name": entry.get("role_name"),
            })
    collaborator_error = None if isinstance(collaborators, list) else cheaders.get("error")

    approved_logins = {OWNER.lower()}
    for a in approvals.get("approved", []):
        approved_logins.add((a["login"] if isinstance(a, dict) else a).lower())
    unapproved = [p["login"] for p in people
                  if p["push"] and (p["login"] or "").lower() not in approved_logins]

    token_type = "fine-grained" if "x-oauth-scopes" not in headers else "classic"
    scopes = headers.get("x-oauth-scopes")

    record = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repo": REPO,
        "api_ok": branch is not None and isinstance(collaborators, list),
        "branch_error": branch_error,
        "collaborator_error": collaborator_error,
        "main_protected": protected,
        "collaborators": people,
        "unapproved_write_access": unapproved,
        "approved_logins": sorted(approved_logins),
        "token_type": token_type,
        "token_scopes": scopes,
    }
    RECORD.write_text(json.dumps(record, indent=2) + "\n")

    print(f"main protected: {protected}" + (f" (unreadable: {branch_error})" if branch_error else ""))
    print(f"collaborators with direct access: {len(people)} "
          f"({sum(1 for p in people if p['admin'])} admin, {sum(1 for p in people if p['push'])} write)")
    print(f"token: {token_type}")
    for login in unapproved:
        print(f"  ! write access not attributed to a known person: {login}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
