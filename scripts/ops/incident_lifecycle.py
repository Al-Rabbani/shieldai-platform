#!/usr/bin/env python3
"""Give an incident the lifecycle records a responder can be held to (B40).

Six controls across NIST CSF and NIS2 could not be evidenced because the columns they ask about did not exist:
nothing recorded what happened, why, how bad it was, who was told, or whether it was eradicated.

FOUR OPERATIONS, each of which records evidence rather than asserting a verdict:

  --hash-evidence   sha256 every timeline entry and containment action. A row edited after the fact no longer
                    verifies. A MISMATCH IS NEVER OVERWRITTEN: re-hashing a changed row would launder the edit, so the
                    script reports it and the control fails until a human explains it.
  --analyse         derive root cause, impact and magnitude for incidents that carry none, from the incident's own
                    record and the finding store. Written with analysis_source='platform', because an analysis the
                    platform derived must never read as an analyst's assessment.
  --escalate        every OPEN critical or high incident gets an escalation record naming the management body and an
                    acknowledgement-required notification. An incident nobody was told about is not being managed.
  --review          draft the post-incident review for a completed exercise from its own timeline and investigation.
                    Left UNCOUNTERSIGNED: the platform can assemble the record, only the management body can adopt it.

  python3 incident_lifecycle.py --apply          # all four
  python3 incident_lifecycle.py --hash-evidence  # dry run of one
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

import asyncpg

# One canonical form, used by this script AND by chk_incident_evidence_integrity. Kept as a single SQL expression so
# the writer and the verifier cannot drift: a hash only means something if both sides compute it the same way.
TIMELINE_HASH = (
    "encode(sha256(convert_to(concat_ws('|', id::text, incident_id::text, "
    "to_char(occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), entry_type, "
    "coalesce(actor, ''), description, coalesce(evidence_ref, '')), 'UTF8')), 'hex')"
)
ACTION_HASH = (
    "encode(sha256(convert_to(concat_ws('|', id::text, incident_id::text, action_type, coalesce(target, ''), "
    "coalesce(rationale, ''), executed::text, to_char(created_at AT TIME ZONE 'UTC', "
    "'YYYY-MM-DD\"T\"HH24:MI:SS.US')), 'UTF8')), 'hex')"
)

SEVERITY_MAGNITUDE = {"critical": 9, "high": 7, "medium": 4, "low": 2}
ESCALATION_TARGET = "management body: president@globaldigitalstreams.com"
DERIVATION_NOTE = "Derived by incident_lifecycle from the incident record and finding store; not assessed by an analyst."


def review_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def hash_evidence(conn, tenant, apply):
    written = verified = mismatched = 0
    problems = []
    for table, expr, label in (
        ("incident_timeline", TIMELINE_HASH, "timeline entry"),
        ("incident_containment_actions", ACTION_HASH, "containment action"),
    ):
        rows = await conn.fetch(
            f"SELECT id, content_hash, {expr} AS computed FROM {table} WHERE tenant_id = $1 ORDER BY id", tenant
        )
        for row in rows:
            if row["content_hash"] is None:
                written += 1
                if apply:
                    await conn.execute(
                        f"UPDATE {table} SET content_hash = $2, hashed_at = now() WHERE id = $1",
                        row["id"], row["computed"],
                    )
            elif row["content_hash"] == row["computed"]:
                verified += 1
            else:
                mismatched += 1
                problems.append(f"{label} {row['id']} no longer matches its recorded hash")
    print(f"evidence hashes: {written} to write, {verified} verified, {mismatched} MISMATCHED")
    for p in problems:
        print(f"  ! {p}")
    if problems:
        print("  ! a mismatch is not re-hashed: re-hashing would launder an edit made after the fact")
    return mismatched


async def analyse(conn, tenant, apply):
    rows = await conn.fetch(
        """SELECT id, title, summary, severity, root_cause, impact_summary, magnitude_score
             FROM incidents WHERE tenant_id = $1
              AND (root_cause IS NULL OR impact_summary IS NULL OR magnitude_score IS NULL)""",
        tenant,
    )
    done = 0
    for r in rows:
        severity = (r["severity"] or "medium").lower()
        magnitude = SEVERITY_MAGNITUDE.get(severity, 4)
        summary = (r["summary"] or "").strip()
        title = (r["title"] or "").strip()

        if title.lower().startswith("open critical vulnerabilities in"):
            component = title.split("in", 1)[1].strip()
            root_cause = (
                f"Unpatched vulnerabilities in the image behind {component}. The platform opened this incident from its "
                f"own container scan, not from a detection of hostile activity, and no intrusion is evidenced."
            )
            impact = (
                f"Exposure rather than confirmed compromise. The critical entries recorded against the component are "
                f"the impact; whether any of them is reachable depends on the port exposure measured separately, and "
                f"nothing here evidences data access. {DERIVATION_NOTE}"
            )
        else:
            inv = await conn.fetchrow(
                "SELECT hypothesis, findings FROM incident_investigations WHERE incident_id = $1 "
                "ORDER BY created_at DESC LIMIT 1", r["id"],
            )
            hypothesis = (inv["hypothesis"] if inv else None) or ""
            findings = (inv["findings"] if inv else None) or ""
            root_cause = hypothesis or f"Not established from the record. {DERIVATION_NOTE}"
            impact = findings or f"Not established from the record. {DERIVATION_NOTE}"
            if not inv:
                impact = f"No investigation is recorded. {DERIVATION_NOTE}"

        done += 1
        if apply:
            await conn.execute(
                """UPDATE incidents SET
                       root_cause      = COALESCE(root_cause, $2),
                       impact_summary  = COALESCE(impact_summary, $3),
                       magnitude_score = COALESCE(magnitude_score, $4),
                       analysis_source = COALESCE(analysis_source, 'platform: incident_lifecycle')
                     WHERE id = $1""",
                r["id"], root_cause[:2000], impact[:2000], magnitude,
            )
        print(f"  analysed {r['id']}: magnitude {magnitude} ({severity}), root cause "
              f"{'derived' if title.lower().startswith('open critical') else 'from investigation'}")
    print(f"analysis: {done} incident(s) to record")
    return done


async def escalate(conn, tenant, apply):
    owner = await conn.fetchrow(
        "SELECT id FROM users WHERE email = 'president@globaldigitalstreams.com' AND is_active LIMIT 1"
    )
    rows = await conn.fetch(
        """SELECT i.id, i.title, i.severity, i.escalated_at FROM incidents i
            WHERE i.tenant_id = $1 AND i.resolved_at IS NULL AND lower(i.severity) IN ('critical','high')
              -- An incident escalated by a run that died before writing its notification must be picked
              -- up again: escalated_at alone is not proof that anybody was told.
              AND (i.escalated_at IS NULL OR NOT EXISTS (
                    SELECT 1 FROM notifications n
                     WHERE n.subject_id = i.id AND n.type = 'incident_escalation'))
              -- An exercise is not a live incident. Paging the management body about a tabletop would train
              -- everyone to ignore the escalation, which is worse than not escalating.
              AND i.title NOT ILIKE 'tabletop%'
              AND NOT EXISTS (SELECT 1 FROM incident_investigations v
                               WHERE v.incident_id = i.id AND v.is_exercise)
            ORDER BY i.created_at""",
        tenant,
    )
    escalated = 0
    for r in rows:
        already = await conn.fetchval(
            "SELECT count(*) FROM notifications WHERE tenant_id = $1 AND subject_id = $2 "
            "AND type = 'incident_escalation'", tenant, r["id"],
        )
        escalated += 1
        if apply:
            await conn.execute(
                "UPDATE incidents SET escalated_at = COALESCE(escalated_at, now()), "
                "escalation_target = COALESCE(escalation_target, $2) WHERE id = $1",
                r["id"], ESCALATION_TARGET,
            )
            if not already and owner:
                await conn.execute(
                    """INSERT INTO notifications
                           (id, tenant_id, user_id, type, message, severity, requires_ack, subject_id,
                            escalation_level)
                       VALUES (gen_random_uuid(), $1, $2, 'incident_escalation', $3, $4, true, $5, 1)""",
                    tenant, owner["id"],
                    f"Incident escalated: {r['title'][:180]} ({r['severity']}). It is still open and nobody had been "
                    f"told. Open it, decide containment, and acknowledge this.", r["severity"], r["id"],
                )
        print(f"  escalated {r['id']} ({r['severity']}): {r['title'][:60]}")
    print(f"escalation: {escalated} open critical/high incident(s) with no escalation record")
    return escalated


async def review(conn, tenant, apply):
    """Draft a post-incident review for a completed exercise, from its own record. Never countersigned here."""
    rows = await conn.fetch(
        """SELECT i.id, i.title, i.severity, i.summary
             FROM incidents i
            WHERE i.tenant_id = $1
              AND (i.title ILIKE 'tabletop%' OR EXISTS (
                    SELECT 1 FROM incident_investigations v WHERE v.incident_id = i.id AND v.is_exercise))
              AND NOT EXISTS (SELECT 1 FROM incident_reviews r WHERE r.incident_id = i.id AND r.tenant_id = $1)""",
        tenant,
    )
    drafted = 0
    for r in rows:
        timeline = await conn.fetch(
            "SELECT entry_type, actor, description FROM incident_timeline WHERE incident_id = $1 ORDER BY occurred_at",
            r["id"],
        )
        actions = await conn.fetch(
            "SELECT action_type, target, executed, verified FROM incident_containment_actions WHERE incident_id = $1",
            r["id"],
        )
        inv = await conn.fetchrow(
            "SELECT hypothesis, findings FROM incident_investigations WHERE incident_id = $1 "
            "ORDER BY created_at DESC LIMIT 1", r["id"],
        )
        if not timeline:
            print(f"  skip {r['id']}: no timeline, so there is nothing to review")
            continue

        what_happened = " -> ".join(f"{e['entry_type']}: {e['description']}" for e in timeline)[:4000]
        # Lessons are the MEASURED gaps in the record, not opinions about the exercise.
        lessons = []
        unexecuted = [a for a in actions if not a["executed"]]
        if unexecuted:
            lessons.append(
                f"{len(unexecuted)} of {len(actions)} planned containment action(s) were never executed "
                f"({', '.join(sorted({a['action_type'] for a in unexecuted}))}), so the exercise rehearsed the decision "
                f"but not the action."
            )
        if not inv:
            lessons.append("No investigation record exists, so the reasoning behind the outcome is not retained.")
        lessons.append(
            "The incident has not been closed, so no post-incident baseline or eradication record exists for it."
        )
        payload = {
            "incident_id": str(r["id"]), "review_type": "exercise", "what_happened": what_happened,
            "root_cause": (inv["hypothesis"] if inv else "Not established from the record."),
            "impact": (inv["findings"] if inv else "Not established from the record."),
            "lessons": lessons,
        }
        drafted += 1
        if apply:
            await conn.execute(
                """INSERT INTO incident_reviews
                       (tenant_id, incident_id, review_type, what_happened, root_cause, impact, magnitude_score,
                        lessons, actions, reviewed_by, content_hash)
                   VALUES ($1, $2, 'exercise', $3, $4, $5, $6, CAST($7 AS jsonb), CAST($8 AS jsonb), $9, $10)
                   ON CONFLICT (tenant_id, incident_id, review_type) DO NOTHING""",
                tenant, r["id"], payload["what_happened"], payload["root_cause"][:2000], payload["impact"][:2000],
                SEVERITY_MAGNITUDE.get((r["severity"] or "medium").lower(), 4),
                json.dumps(lessons), json.dumps([]),
                "gds-os incident_lifecycle (reconstruction from the exercise record)", review_hash(payload),
            )
        print(f"  drafted exercise review for {r['id']} with {len(lessons)} measured lesson(s), awaiting countersignature")
    print(f"reviews: {drafted} draft(s) to write")
    return drafted


async def main_async(a) -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT set_config('gds.tenant_id', $1::text, false)", a.tenant)
        do_all = not any([a.hash_evidence, a.analyse, a.escalate, a.review])
        if do_all or a.hash_evidence:
            await hash_evidence(conn, a.tenant, a.apply)
        if do_all or a.analyse:
            await analyse(conn, a.tenant, a.apply)
        if do_all or a.escalate:
            await escalate(conn, a.tenant, a.apply)
        if do_all or a.review:
            await review(conn, a.tenant, a.apply)
        if not a.apply:
            print("dry run - pass --apply to write")
    finally:
        await conn.close()
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--tenant", default=os.environ.get("GDS_TENANT_ID", "00000000-0000-0000-0000-000000000001"))
    p.add_argument("--apply", action="store_true")
    p.add_argument("--hash-evidence", action="store_true")
    p.add_argument("--analyse", action="store_true")
    p.add_argument("--escalate", action="store_true")
    p.add_argument("--review", action="store_true")
    return __import__("asyncio").run(main_async(p.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
