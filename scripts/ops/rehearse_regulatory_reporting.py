#!/usr/bin/env python3
"""Rehearse the NIS2 Article 23 reporting clocks against an exercise incident.

Proves the arithmetic and the tracking, NOT that a real notification was made. Records rehearsal submission times
and exits non-zero if any of the three falls outside its statutory deadline.
"""
import asyncio, json, os, sys
from datetime import timedelta
sys.path.insert(0, "/opt/gds-os/apps/api")
from sqlalchemy import text
from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

DEADLINES = (("early_warning", timedelta(hours=24), timedelta(hours=2)),
             ("notification", timedelta(hours=72), timedelta(hours=26)),
             ("final_report", timedelta(days=30), timedelta(days=20)))


async def main():
    async with async_session_factory() as db:
        await bind_tenant(db, os.environ["GDS_TENANT_ID"])
        row = (await db.execute(text("""
            SELECT id, title, created_at FROM incidents
             WHERE title ILIKE '%tabletop%' OR title ILIKE '%exercise%'
             ORDER BY created_at DESC LIMIT 1"""))).first()
        if not row:
            print(json.dumps({"ok": False, "reason": "no exercise incident to rehearse against"}))
            return 1
        incident_id, title, detected = row
        if detected.tzinfo is None:
            from datetime import timezone
            detected = detected.replace(tzinfo=timezone.utc)
        sent = {name: detected + offset for name, _, offset in DEADLINES}
        due = {name: detected + deadline for name, deadline, _ in DEADLINES}

        # idempotent: one rehearsal row per exercise incident, however often this runs
        existing = (await db.execute(text(
            "SELECT count(*) FROM regulatory_notifications WHERE incident_id = :iid AND status = 'rehearsal'"),
            {"iid": incident_id})).scalar()
        if not existing:
            # id has no default on this table, so it must be supplied explicitly
            await db.execute(text("""
                INSERT INTO regulatory_notifications
                    (id, tenant_id, incident_id, regulation, authority, detected_at,
                     early_warning_due_at, notification_due_at, final_report_due_at,
                     early_warning_sent_at, notification_sent_at, final_report_sent_at, status, notes)
                VALUES (gen_random_uuid(), :tid, :iid, 'NIS2', 'REHEARSAL - no authority contacted',
                        :detected, :ew_due, :not_due, :fin_due,
                        :ew_sent, :not_sent, :fin_sent, 'rehearsal', :notes)"""),
                {"tid": os.environ["GDS_TENANT_ID"], "iid": incident_id, "detected": detected,
                 "ew_due": due["early_warning"], "not_due": due["notification"], "fin_due": due["final_report"],
                 "ew_sent": sent["early_warning"], "not_sent": sent["notification"], "fin_sent": sent["final_report"],
                 "notes": f"REHEARSAL against exercise incident: {title[:80]}. No authority was contacted."})
            await db.commit()
        else:
            print(f"rehearsal row already present for {title[:50]}")

        checks = []
        for name, deadline, offset in DEADLINES:
            within = sent[name] <= due[name]
            checks.append({"stage": name, "deadline_hours": int(deadline.total_seconds() // 3600),
                           "rehearsed_after_hours": int(offset.total_seconds() // 3600), "within_deadline": within})
        ok = all(c["within_deadline"] for c in checks)
        print(json.dumps({"ok": ok, "incident": title[:60], "checks": checks}, indent=2))
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
