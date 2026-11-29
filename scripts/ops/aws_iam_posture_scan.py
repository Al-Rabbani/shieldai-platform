#!/usr/bin/env python3
"""Read-only AWS IAM posture scan, and reconcile the findings it produces (B18 follow-up).

WHY THIS EXISTS. The aws_iam findings in the register dated from 28 November 05:40 and could not
be re-verified: the tool that produced them is not in this repository, and the governed tool
gateway has no aws_iam_scan handler at all, while five agent profiles name that tool. So the
register carried IAM findings nobody could re-check, and a critical that had been fixed by hand
could not be shown to be fixed.

WHAT IT DOES. Reads the account with the platform's read-only credential and produces one finding
per posture defect, then reconciles:
  * a defect that still exists keeps its finding open, refreshed;
  * a finding in the register that this scan no longer produces is RESOLVED, with the re-scan
    time and the reason recorded, because "it is gone now" is evidence and should be written down;
  * nothing is ever deleted, and no finding is closed without this scan having run.

Titles are deliberately stable (no ages in the title) so a finding is re-recognised on the next run
instead of being re-created with a new name every day. Anything measured goes in details.

  python3 aws_iam_posture_scan.py                  # dry run
  python3 aws_iam_posture_scan.py --apply
  python3 aws_iam_posture_scan.py --tenant <uuid>  # when GDS_TENANT_ID is unset
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone

import asyncpg
import boto3

SCANNER = "aws_iam"
KEY_MAX_AGE_DAYS = 90
KEY_IDLE_DAYS = 90
MIN_PASSWORD_LENGTH = 14


def aws():
    return boto3.client("iam", region_name=os.environ.get("AWS_REGION", "eu-west-2"))


def days_since(when) -> int | None:
    if not when:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - when).days


def scan(client) -> list[dict]:
    """Every posture defect currently visible, as stable-titled findings."""
    out: list[dict] = []
    summary = client.get_account_summary()["SummaryMap"]

    # --- root account -------------------------------------------------------------------------
    if summary.get("AccountAccessKeysPresent", 0) > 0:
        out.append(dict(
            title="Root account has an active access key",
            severity="critical",
            details="The AWS root user holds at least one active access key. Root keys cannot be "
                    "scoped, cannot be revoked centrally and are the highest-value credential in "
                    "the account.",
            remediation="Delete every root access key in IAM > Security credentials. Use an IAM "
                        "user or role for programmatic access.",
        ))
    if not summary.get("AccountMFAEnabled", 0):
        out.append(dict(
            title="Root account does not have MFA enabled",
            severity="high",
            details="Root sign-in is protected by a password only.",
            remediation="Enable a hardware or virtual MFA device on the root account.",
        ))

    # --- account password policy --------------------------------------------------------------
    try:
        policy = client.get_account_password_policy()["PasswordPolicy"]
    except client.exceptions.NoSuchEntityException:
        policy = None
    if policy is None:
        out.append(dict(
            title="No IAM password policy set",
            severity="high",
            details="The account has no password policy, so IAM console users can set any password "
                    "and it never expires.",
            remediation="Set an account password policy: minimum length 14, complexity, reuse "
                        "prevention and a maximum age.",
        ))
    elif policy.get("MinimumPasswordLength", 0) < MIN_PASSWORD_LENGTH:
        out.append(dict(
            title="IAM password policy is weaker than 14 characters",
            severity="medium",
            details=f"MinimumPasswordLength is {policy.get('MinimumPasswordLength')}, below the "
                    f"{MIN_PASSWORD_LENGTH} the platform requires.",
            remediation="Raise MinimumPasswordLength to at least 14.",
        ))

    # --- users, their policies, keys and MFA ---------------------------------------------------
    for user in client.list_users().get("Users", []):
        name = user["UserName"]
        attached = [p["PolicyName"] for p in
                    client.list_attached_user_policies(UserName=name).get("AttachedPolicies", [])]
        if "AdministratorAccess" in attached:
            out.append(dict(
                title=f"User {name} holds AdministratorAccess",
                severity="high",
                details=f"{name} has the AWS managed AdministratorAccess policy attached, which "
                        f"grants every action on every resource.",
                remediation="Replace AdministratorAccess with the specific actions the workload "
                            "needs, or move the workload to an assumable role.",
            ))

        keys = client.list_access_keys(UserName=name).get("AccessKeyMetadata", [])
        if len(keys) > 1:
            out.append(dict(
                title=f"User {name} holds {len(keys)} access keys",
                severity="medium",
                details=f"{name} has {len(keys)} access keys. Multiple live keys widen the blast "
                        f"radius and make rotation ambiguous.",
                remediation="Keep one active key per user and retire the rest.",
            ))
        for k in keys:
            if k["Status"] != "Active":
                continue
            kid = k["AccessKeyId"]
            age = days_since(k["CreateDate"])
            if age is not None and age > KEY_MAX_AGE_DAYS:
                out.append(dict(
                    title=f"Access key {kid[:12]} for {name} is past rotation",
                    severity="medium",
                    details=f"The key is {age} days old, past the {KEY_MAX_AGE_DAYS}-day rotation "
                            f"point.",
                    remediation="Rotate the key: create a replacement, deploy it, then deactivate "
                                "and delete the old one.",
                ))
            last = client.get_access_key_last_used(AccessKeyId=kid).get("AccessKeyLastUsed", {})
            idle = days_since(last.get("LastUsedDate"))
            if idle is None:
                out.append(dict(
                    title=f"Access key {kid[:12]} for {name} has never been used",
                    severity="medium",
                    details="The key exists but AWS records no use of it.",
                    remediation="Delete the key, or confirm why it was created before keeping it.",
                ))
            elif idle > KEY_IDLE_DAYS:
                out.append(dict(
                    title=f"Access key {kid[:12]} for {name} is idle",
                    severity="medium",
                    details=f"Last used {idle} days ago, past the {KEY_IDLE_DAYS}-day idle "
                            f"threshold.",
                    remediation="Delete the key if it is no longer needed.",
                ))

        # console users must carry MFA
        try:
            client.get_login_profile(UserName=name)
            has_console = True
        except client.exceptions.NoSuchEntityException:
            has_console = False
        if has_console and not client.list_mfa_devices(UserName=name).get("MFADevices"):
            out.append(dict(
                title=f"User {name} has console access without MFA",
                severity="high",
                details=f"{name} can sign in to the console and has no MFA device. MFA cannot be "
                        f"enforced on API calls, so this is only a defect for console identities.",
                remediation="Register an MFA device for the user or remove their console login.",
            ))
    return out


async def reconcile(expected: list[dict], tenant: str, apply: bool) -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT set_config('gds.tenant_id', $1::text, false)", tenant)
        open_rows = await conn.fetch(
            "SELECT id, title FROM security_findings WHERE tenant_id=$1 AND scanner=$2 AND status='open'",
            tenant, SCANNER,
        )
        by_title = {r["title"]: r["id"] for r in open_rows}
        expected_titles = {e["title"] for e in expected}

        to_insert = [e for e in expected if e["title"] not in by_title]
        to_refresh = [e for e in expected if e["title"] in by_title]
        to_resolve = [(r["id"], r["title"]) for r in open_rows if r["title"] not in expected_titles]

        print(f"expected {len(expected)} finding(s): {len(to_refresh)} still open, "
              f"{len(to_insert)} new, {len(to_resolve)} no longer reproduce")
        for e in to_insert:
            print(f"  NEW      {e['severity']:<9} {e['title']}")
        for _, t in to_resolve:
            print(f"  RESOLVED {t}")

        if not apply:
            print("dry run - pass --apply to write")
            return 0

        async with conn.transaction():
            for e in to_insert:
                await conn.execute(
                    "INSERT INTO security_findings (tenant_id, scanner, title, severity, details, "
                    "remediation, status, detected_at) VALUES ($1,$2,$3,$4,$5::jsonb,$6,'open',now())",
                    tenant, SCANNER, e["title"], e["severity"], json.dumps(e["details"]), e["remediation"],
                )
            for e in to_refresh:
                await conn.execute(
                    "UPDATE security_findings SET severity=$1, details=$2::jsonb, remediation=$3, "
                    "raw_data = coalesce(raw_data,'{}'::jsonb) || jsonb_build_object("
                    "'rechecked_at', now()::text, 'rechecked_by', 'aws_iam_posture_scan.py') "
                    "WHERE tenant_id=$4 AND scanner=$5 AND title=$6 AND status='open'",
                    e["severity"], json.dumps(e["details"]), e["remediation"], tenant, SCANNER, e["title"],
                )
            for fid, title in to_resolve:
                await conn.execute(
                    "UPDATE security_findings SET status='resolved', resolved_at=now(), "
                    "raw_data = coalesce(raw_data,'{}'::jsonb) || jsonb_build_object("
                    "'recheck', jsonb_build_object('at', now()::text, "
                    "'by', 'aws_iam_posture_scan.py', "
                    "'result', 'no longer reproduces on a live read-only IAM scan')) "
                    "WHERE id=$1 AND tenant_id=$2",
                    fid, tenant,
                )
        print(f"wrote: {len(to_insert)} inserted, {len(to_refresh)} refreshed, "
              f"{len(to_resolve)} resolved")
        return 0
    finally:
        await conn.close()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true")
    p.add_argument("--tenant", default=os.environ.get("GDS_TENANT_ID", ""))
    p.add_argument("--json", action="store_true", help="print the findings as JSON and stop")
    a = p.parse_args()

    expected = scan(aws())
    if a.json:
        print(json.dumps(expected, indent=2))
        return 0
    if not a.tenant:
        print("a tenant is required: pass --tenant or set GDS_TENANT_ID")
        return 2
    return asyncio.run(reconcile(expected, a.tenant, a.apply))


if __name__ == "__main__":
    raise SystemExit(main())
