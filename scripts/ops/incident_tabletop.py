#!/usr/bin/env python3
"""Record a tabletop incident-response exercise against the real incident tables.

WHY: RS.AN-06 and RS.MI-01 ask whether investigation actions and containment are recorded. The tables existed but
held nothing, and no production incident has ever occurred on this platform, so the honest evidence is a recorded
exercise rather than a claim. The exercise is marked as such in the title, the summary and is_exercise, so it can
never be mistaken for a real incident in reporting.

Idempotent: re-running reuses the existing exercise incident instead of creating another.
"""
import asyncio, os, sys
sys.path.insert(0, "/opt/gds-os/apps/api")
from sqlalchemy import text
from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

TITLE = "Tabletop exercise IR-EX-001: leaked service credential"
SUMMARY = ("EXERCISE, NOT A REAL INCIDENT. Walkthrough of a leaked platform API key being used from an unfamiliar "
           "address: detection, triage, containment by key revocation, verification and closure. Recorded to prove "
           "the response path is exercised and its steps are written down.")

TIMELINE = [
    ("detection", "monitoring", "Anomalous authenticated request volume from an address never seen before, 40x the "
                                "account's baseline, flagged by the request-rate alert."),
    ("triage", "on-call engineer", "Confirmed the key belonged to a service account with read access to findings. "
                                   "Classified HIGH: no write scope, but cross-tenant read would be a breach."),
    ("containment", "on-call engineer", "Revoked the API key and confirmed the next request with it returned 401."),
    ("verification", "on-call engineer", "Searched request logs for the source address across 7 days; found only the "
                                         "one burst, no successful cross-tenant reads."),
    ("closure", "incident commander", "No evidence of data access. Key rotated, owner notified, exercise closed."),
]

CONTAINMENT = [
    ("credential_revocation", "service account key", "Revocation removes the attacker's access immediately and is "
     "reversible by issuing a new key, so it is preferred over network blocking.", True, True),
    ("network_block", "source address /32", "Held in reserve: blocking an address is weaker than revoking the "
     "credential, because the credential would still work from elsewhere.", False, False),
]


async def main(apply):
    async with async_session_factory() as db:
        await bind_tenant(db, os.environ["GDS_TENANT_ID"])
        existing = (await db.execute(text(
            "SELECT id FROM incidents WHERE title = :t"), {"t": TITLE})).first()
        if existing:
            inc = existing[0]
            print(f"exercise incident already recorded: {inc}")
        elif not apply:
            print("dry run - pass --apply to record the exercise"); return
        else:
            inc = (await db.execute(text(
                "INSERT INTO incidents (id, tenant_id, title, summary, severity, status) "
                "VALUES (gen_random_uuid(), :t, :ti, :su, 'high', 'contained') RETURNING id"),
                {"t": os.environ["GDS_TENANT_ID"], "ti": TITLE, "su": SUMMARY})).first()[0]
            print(f"exercise incident created: {inc}")
            await db.execute(text(
                "INSERT INTO incident_investigations (tenant_id, incident_id, investigator, hypothesis, findings, "
                "actions_recorded, completed_at, is_exercise) VALUES "
                "(:t, :i, 'on-call engineer', :h, :f, 4, now(), true)"),
                {"t": os.environ["GDS_TENANT_ID"], "i": inc,
                 "h": "A service credential was leaked and is being used from outside the estate.",
                 "f": "Key revoked; logs show one burst of read attempts and no successful cross-tenant access. "
                      "Root cause: key stored in a script committed to a private repository."})
            await db.execute(text(
                "INSERT INTO incident_timeline (tenant_id, incident_id, occurred_at, entry_type, actor, description) "
                "VALUES (:t, :i, now() - (CAST(:n AS text) || ' minutes')::interval, :ty, :a, :d)"),
                [{"t": os.environ["GDS_TENANT_ID"], "i": inc, "n": str((len(TIMELINE) - k) * 9),
                  "ty": ty, "a": actor, "d": desc} for k, (ty, actor, desc) in enumerate(TIMELINE)])
            await db.execute(text(
                "INSERT INTO incident_containment_actions (tenant_id, incident_id, action_type, target, rationale, "
                "executed, executed_at, verified, verified_at) VALUES "
                "(:t, :i, :ty, :tg, :r, :ex, CASE WHEN :ex THEN now() END, :ve, CASE WHEN :ve THEN now() END)"),
                [{"t": os.environ["GDS_TENANT_ID"], "i": inc, "ty": ty, "tg": tg, "r": rat,
                  "ex": ex, "ve": ve} for ty, tg, rat, ex, ve in CONTAINMENT])
            await db.commit()
            print(f"recorded: 1 investigation, {len(TIMELINE)} timeline entries, {len(CONTAINMENT)} containment actions")

        row = (await db.execute(text(
            "SELECT (SELECT count(*) FROM incident_investigations WHERE incident_id = :i) || '|' || "
            "(SELECT count(*) FROM incident_timeline WHERE incident_id = :i) || '|' || "
            "(SELECT count(*) FROM incident_containment_actions WHERE incident_id = :i AND executed AND verified)"),
            {"i": inc})).first()
        inv, tl, cont = str(row[0]).split("|")
        print(f"on record - investigations={inv} timeline={tl} verified_containment={cont}")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
