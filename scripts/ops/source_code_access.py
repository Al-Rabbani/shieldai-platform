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
                    help="attribute this login's write access to a known person")
    ap.add_argument("--basis", default="confirmed by the owner",
                    help="the evidence the attribution rests on, recorded verbatim")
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
                approvals.setdefault("approved", []).append({
                    "login": login,
                    "basis": args.basis,
                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                })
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

    # The detail needs Administration permission, which the host's fine-grained token deliberately does not have. When
    # it is readable the record is refreshed; when it is not, the last verification is carried forward WITH ITS DATE,
    # so the collector can fail on an old one instead of reading a stale "protected" as a current guarantee.
    dstatus, detail, dheaders = api(f"/repos/{REPO}/branches/main/protection")
    previous = {}
    if RECORD.exists():
        try:
            previous = (json.loads(RECORD.read_text()).get("protection") or {})
        except ValueError:
            previous = {}
    if dstatus == 200 and isinstance(detail, dict):
        protection = {
            "readable": True,
            "allow_force_pushes": bool((detail.get("allow_force_pushes") or {}).get("enabled")),
            "allow_deletions": bool((detail.get("allow_deletions") or {}).get("enabled")),
            "enforce_admins": bool((detail.get("enforce_admins") or {}).get("enabled")),
            "required_reviews": bool((detail.get("required_pull_request_reviews") or {}).get("required_approving_review_count")),
            "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "verified_by": f"a {token_type} GitHub token with Administration permission (supplied for the check, not stored on the host)",
        }
    else:
        protection = dict(previous)
        protection["readable"] = False
        protection["unreadable_reason"] = dheaders.get("error")
        if not protection.get("verified_at"):
            protection["verified_at"] = None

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
        "protection": protection,
    }
    RECORD.write_text(json.dumps(record, indent=2) + "\n")

    print(f"main protected: {protected}" + (f" (unreadable: {branch_error})" if branch_error else ""))
    print(f"collaborators with direct access: {len(people)} "
          f"({sum(1 for p in people if p['admin'])} admin, {sum(1 for p in people if p['push'])} write)")
    print(f"token: {token_type}")
    if protection.get("readable"):
        print(f"protection detail: force-push {protection['allow_force_pushes']}, "
              f"deletion {protection['allow_deletions']}, admins enforced {protection['enforce_admins']}")
    elif protection.get("verified_at"):
        print(f"protection detail: not readable with this token ({protection.get('unreadable_reason')}); "
              f"last verified {protection['verified_at']} by {protection.get('verified_by')}")
    else:
        print("protection detail: never verified, so what 'protected' means here is unknown")
    for login in unapproved:
        print(f"  ! write access not attributed to a known person: {login}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
