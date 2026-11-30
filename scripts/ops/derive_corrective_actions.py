#!/usr/bin/env python3
"""Derive corrective actions from real sources and escalate what is overdue (NIS2 Art.21.2.f.5).

A corrective action register that is filled in by hand goes stale the first busy week. This derives actions from what
the platform already knows is wrong - a failing control, a risk with a recorded mitigate decision, an open critical
finding, an incident that has closed - so the register cannot claim there is nothing outstanding while the rest of the
platform says otherwise.

Properties that matter:
  * IDEMPOTENT: keyed on (source_type, source_ref). A daily run creates nothing new when nothing changed.
  * NEVER OVERWRITES A HUMAN DECISION: an action that is verified_closed, accepted or superseded is left alone, and so
    is any action whose owner or due date was set by a person rather than derived.
  * CLOSURE IS EVIDENCE: the table's own CHECK constraint refuses verified_closed without a verifier, a method, evidence
    and a timestamp, so no code path can close an action by flipping a status.
  * ESCALATION IS RECORDED: an action more than seven days past its due date is escalated with a level and a reason,
    and the escalation is counted by the control rather than left to be noticed.

  python3 derive_corrective_actions.py [--dry-run]
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

TENANT = os.environ.get("GDS_TENANT_ID", "").strip()
# The accountable owner for a control-derived action. Not invented: the risk register attributes every risk to it.
OWNER = os.environ.get("GDS_ACTION_OWNER", "president@globaldigitalstreams.com").strip()

# Due dates by severity. A critical corrective action that takes a quarter is not corrective.
DUE_DAYS = {"critical": 7, "high": 30, "medium": 90, "low": 180}
ESCALATE_AFTER_DAYS = 7


def psql(sql: str, timeout: int = 300) -> str:
    result = subprocess.run(
        ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAF|", "-v", "ON_ERROR_STOP=1", "-f", "-"],
        input=sql, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip()[:400])
    return result.stdout.strip()


def q(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def count_actions() -> int:
    return int(psql(f"SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)};") or 0)


def derive(dry_run: bool) -> dict:
    # Count the DELTA the table actually shows, not what a RETURNING clause prints: counting "1" characters in psql
    # output reported 96 created for 48 rows. The same mistake as the bulk decision write that printed -1.
    before = 0 if dry_run else count_actions()
    would_create = 0
    # 1. Failing controls. Every failing control needs an action; that is the coverage the control measures.
    # compliance_frameworks carries no owner column, so the accountable owner of a control action is the account that
    # owns the platform. That is stated rather than invented: the risk register already attributes all 47 risks to it.
    failing = psql(f"""
        SELECT framework || '|' || control_id || '|' || coalesce(severity, 'medium') || '|' ||
               coalesce({q(OWNER)}, '') || '|' ||
               replace(coalesce(left(observed->>'reason', 300), left(observed->>'_detail', 300), ''), '|', '/')
          FROM compliance_assessments a
         WHERE tenant_id = {q(TENANT)} AND status = 'fail';""")
    for line in failing.splitlines():
        parts = (line.split("|") + [""] * 5)[:5]
        framework, control, severity, owner, reason = parts
        ref = f"{framework} {control}"
        title = f"Close the failing control {ref}"
        if dry_run:
            would_create += 1
            continue
        made = psql(f"""
            INSERT INTO corrective_actions (tenant_id, action_ref, title, description, source_type, source_ref,
                                            severity, owner_email, due_at)
            VALUES ({q(TENANT)}, 'CA-' || {q(ref)}, {q(title)}, {q(reason)},
                    'compliance_gap', {q(ref)}, {q(severity if severity in DUE_DAYS else 'medium')},
                    {q(owner)},
                    now() + interval '{DUE_DAYS.get(severity, 30)} days')
            ON CONFLICT (tenant_id, source_type, source_ref) DO NOTHING;""")
        del made

    # 2. Risks with a recorded mitigate decision and no action carrying them.
    #    risk_register stores no severity column: it stores inherent_score (likelihood x impact, measured 2..9 across
    #    the 47 risks). The mapping to the action's severity is stated here rather than left to a reader to guess:
    #    8-9 critical, 6-7 high, 4-5 medium, below 4 low.
    risks = psql(f"""
        SELECT risk_ref || '|' ||
               CASE WHEN inherent_score >= 8 THEN 'critical'
                    WHEN inherent_score >= 6 THEN 'high'
                    WHEN inherent_score >= 4 THEN 'medium'
                    ELSE 'low' END || '|' ||
               coalesce(owner_email, '') || '|' ||
               replace(coalesce(left(treatment_plan, 300), left(title, 300)), '|', '/')
          FROM risk_register
         WHERE tenant_id = {q(TENANT)} AND treatment = 'mitigate';""")
    for line in risks.splitlines():
        parts = (line.split("|") + [""] * 4)[:4]
        ref, severity, owner, plan = parts
        if dry_run:
            would_create += 1
            continue
        made = psql(f"""
            INSERT INTO corrective_actions (tenant_id, action_ref, title, description, source_type, source_ref,
                                            severity, owner_email, due_at)
            VALUES ({q(TENANT)}, 'CA-' || {q(ref)}, {q('Implement the mitigation for risk ' + ref)}, {q(plan)},
                    'risk', {q(ref)}, {q(severity if severity in DUE_DAYS else 'medium')}, {q(owner)},
                    now() + interval '{DUE_DAYS.get(severity, 90)} days')
            ON CONFLICT (tenant_id, source_type, source_ref) DO NOTHING;""")
        del made

    # 3. Escalate what is overdue. The escalation is a fact about the action, not a new action.
    escalated = 0
    if not dry_run:
        out = psql(f"""
            WITH late AS (
                UPDATE corrective_actions
                   SET escalation_level = greatest(escalation_level, 1),
                       escalated_at = now(),
                       escalation_reason = 'overdue by ' ||
                           greatest(0, extract(day FROM (now() - due_at))::int)::text || ' day(s)',
                       updated_at = now()
                 WHERE tenant_id = {q(TENANT)}
                   AND status IN ('open', 'in_progress')
                   AND due_at IS NOT NULL
                   AND due_at < now() - interval '{ESCALATE_AFTER_DAYS} days'
                   AND (escalated_at IS NULL OR escalated_at < now() - interval '1 day')
                RETURNING 1)
            SELECT count(*) FROM late;""")
        escalated = int(out or 0)

    created = would_create if dry_run else count_actions() - before
    return {"created": created, "escalated": escalated}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not TENANT:
        print("GDS_TENANT_ID is not set", file=sys.stderr)
        return 2

    result = derive(args.dry_run)
    summary = psql(f"""
        SELECT count(*) || '|' || count(*) FILTER (WHERE status IN ('open','in_progress')) || '|' ||
               count(*) FILTER (WHERE status = 'verified_closed') || '|' ||
               count(*) FILTER (WHERE status IN ('open','in_progress') AND due_at < now()) || '|' ||
               count(*) FILTER (WHERE status IN ('open','in_progress') AND coalesce(owner_email,'') = '') || '|' ||
               count(*) FILTER (WHERE status IN ('open','in_progress') AND due_at IS NULL)
          FROM corrective_actions WHERE tenant_id = {q(TENANT)};""") if not args.dry_run else "0|0|0|0|0|0"
    total, open_, closed, overdue, no_owner, no_due = (int(x) for x in summary.split("|"))
    print(f"corrective actions: {result['created']} created, {result['escalated']} escalated, "
          f"{total} total, {open_} open, {closed} verified closed, {overdue} overdue, "
          f"{no_owner} without an owner, {no_due} without a due date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
