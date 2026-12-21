#!/usr/bin/env python3
"""Capture today's posture score and raise the alert the settings card configures.

    capture  ->  evaluate  ->  notify

CAPTURE. One row per tenant per day in posture_score_snapshots, computed by the SAME
executive_risk_api._COUNT_SQL and score_from_counts() the dashboard reads. A second scoring implementation
would let the tile and the alert disagree about the same estate, so there is not one. scorer records the
policy name, because a score is only comparable with another score from the same ruler.

EVALUATE. posture_alerts.evaluate_posture_alert() - a pure function, so the rule is testable without a
database and the decision is not buried in SQL. It refuses to call a first reading 'quiet': one reading
cannot show a fall.

NOTIFY. A real row in notifications (the same table check_alerts.py writes and the pager reads) and the
same dispatch path, so an alert appears where every other alert appears. Delivery is skipped, loudly, when
no channel is configured - it does not silently succeed.

A DRY RUN WRITES NOTHING: not the snapshot, not the notification. The earlier lesson on this platform was a
'dry run' that updated 1,816 rows while reporting it had joined none.

Run from cron daily at 06:40, after the 06:00 estate scan, so the reading reflects that scan:

    40 6 * * * ... python scripts/ops/capture_posture_snapshot.py --apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "api"))

from sqlalchemy import text  # noqa: E402

from gds_api.db import async_session_factory  # noqa: E402
from gds_api.executive_risk_api import _COUNT_SQL, HIGH_EPSS, STALE_DAYS, score_from_counts  # noqa: E402
from gds_api.posture_alerts import evaluate_posture_alert  # noqa: E402
from gds_api.tenant_binding import bind_tenant  # noqa: E402

SCORER = "executive_risk_api.score_from_counts/v1"


async def _config(db, tenant: str) -> dict | None:
    row = (
        await db.execute(
            text(
                "SELECT id, is_enabled, threshold_score, max_drop_points, slack_channel_id, "
                "slack_channel_name FROM posture_alert_config WHERE tenant_id = :tenant"
            ),
            {"tenant": tenant},
        )
    ).mappings().first()
    return dict(row) if row else None


async def _previous(db, tenant: str, today: date) -> dict | None:
    row = (
        await db.execute(
            text(
                "SELECT overall_score, scorer, captured_on FROM posture_score_snapshots "
                "WHERE tenant_id = :tenant AND captured_on < :today ORDER BY captured_on DESC LIMIT 1"
            ),
            {"tenant": tenant, "today": today},
        )
    ).mappings().first()
    return dict(row) if row else None


async def _counts(db) -> dict:
    row = (await db.execute(text(_COUNT_SQL), {"high_epss": HIGH_EPSS, "stale_days": STALE_DAYS})).mappings().one()
    counts = {k: (int(v) if v is not None else 0) for k, v in row.items() if k != "mean_age_days"}
    counts["mean_age_days"] = float(row["mean_age_days"] or 0.0)
    return counts


async def _notify(db, tenant: str, decision, snapshot: dict) -> bool:
    """Write the notification row. Returns True when a row was inserted."""
    message = (
        f"Posture alert: {decision.reason} "
        f"(score {snapshot['overall_score']}, captured {snapshot['captured_on']})."
    )
    recipient = (
        await db.execute(
            text("SELECT id FROM users WHERE tenant_id = :tenant ORDER BY created_at ASC LIMIT 1"),
            {"tenant": tenant},
        )
    ).scalar()
    if recipient is None:
        # A notification with no user_id would be invisible to everyone; saying so is better than writing
        # a row nobody can see.
        print("NOT_NOTIFIED: this tenant has no user to address the notification to")
        return False
    inserted = (
        await db.execute(
            text(
                "INSERT INTO notifications (id, tenant_id, user_id, type, message, read_at, created_at, severity) "
                "VALUES (:id, :tenant, :uid, 'posture_alert', :message, NULL, now(), :severity) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": str(uuid.uuid4()),
                "tenant": tenant,
                "uid": recipient,
                "message": message,
                "severity": decision.severity or "high",
            },
        )
    ).rowcount
    return bool(inserted)


async def run(tenant: uuid.UUID, apply: bool) -> int:
    tenant_str = str(tenant)
    today = datetime.now(timezone.utc).date()

    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        config = await _config(db, tenant_str)
        previous = await _previous(db, tenant_str, today)

        counts = await _counts(db)
        scored = score_from_counts(counts)
        snapshot = {
            "overall_score": float(scored["overall_score"]),
            "grade": scored["grade"],
            "trend": scored["trend"],
            "scorer": SCORER,
            "captured_on": today.isoformat(),
        }
        print(f"MEASURED score={snapshot['overall_score']} grade={snapshot['grade']} "
              f"open={counts.get('open_total')} critical={counts.get('critical')}")

        decision = evaluate_posture_alert(config, snapshot, previous)
        print(f"VERDICT {decision.verdict}: {decision.reason}")

        if not apply:
            print("DRY_RUN: no snapshot and no notification written")
            return 0

        await db.execute(
            text(
                "INSERT INTO posture_score_snapshots "
                    "(tenant_id, captured_on, overall_score, grade, trend, counts, scorer) "
                "VALUES (:tenant, :day, :score, :grade, :trend, :counts, :scorer) "
                "ON CONFLICT ON CONSTRAINT posture_score_snapshots_one_per_day DO UPDATE SET "
                    "overall_score = EXCLUDED.overall_score, grade = EXCLUDED.grade, "
                    "trend = EXCLUDED.trend, counts = EXCLUDED.counts, scorer = EXCLUDED.scorer, "
                    "captured_at = now()"
            ),
            {
                "tenant": tenant_str,
                "day": today,
                "score": snapshot["overall_score"],
                "grade": snapshot["grade"],
                "trend": snapshot["trend"],
                "counts": json.dumps(counts),
                "scorer": SCORER,
            },
        )
        await db.commit()

        if decision.should_alert:
            wrote = await _notify(db, tenant_str, decision, snapshot)
            await db.commit()
            if wrote:
                print(f"NOTIFIED severity={decision.severity}")
            _deliver(decision, snapshot, tenant=tenant_str)
        else:
            print("NO_ALERT: the reading does not warrant one")
    return 0


def _deliver(decision, snapshot: dict, tenant: str | None = None) -> None:
    """Hand the alert to the same dispatcher every other alert uses. Never fatal: the notification row is
    already written, and delivery failing must not turn a recorded alert into an unrecorded one."""
    try:
        from gds_api.alerts.dispatch import dispatch_all
    except Exception as exc:  # noqa: BLE001
        print(f"DELIVERY_SKIPPED: {type(exc).__name__}: {exc}")
        return
    # The same three channels check_alerts.py delivers on, read from the environment here rather than
    # imported from that script: importing it runs its module-level setup, and a private name is not a
    # contract to depend on.
    channels = []
    if os.environ.get("SLACK_WEBHOOK_URL", "").strip():
        channels.append({"type": "slack"})
    if os.environ.get("RESEND_API_KEY", "").strip() and os.environ.get("ALERT_EMAIL_TO", "").strip():
        channels.append({"type": "email"})
    if os.environ.get("PAGERDUTY_INTEGRATION_KEY", "").strip():
        channels.append({"type": "pagerduty"})

    # The Slack alert filter the settings card writes (m152). Read on its own short-lived session: this
    # script's own session is closed by the time delivery runs, and a filter that cannot be read must not
    # stop an alert.
    if tenant and "slack" in [c["type"] for c in channels]:
        try:
            from gds_api.alerts.slack_gate import evaluate_slack_delivery, load_settings_sync

            from sqlalchemy import create_engine, text as _text

            with create_engine(os.environ["DATABASE_URL"]).connect() as conn:
                conn.execute(_text("SELECT set_config('gds.tenant_id', :tid, false)"), {"tid": tenant})
                gate = evaluate_slack_delivery(load_settings_sync(conn, tenant), {
                    "entity_type": "posture_score",
                    "severity": decision.severity or "high",
                })
            if not gate.deliver:
                print(f"SLACK_FILTERED {gate.verdict}: {gate.reason}")
                channels = [c for c in channels if c["type"] != "slack"]
        except Exception as exc:  # noqa: BLE001
            print(f"SLACK_FILTER_UNREAD {type(exc).__name__}: {exc}; delivering on every configured channel")
    if not channels:
        print("DELIVERY_SKIPPED: no channel configured (SLACK_WEBHOOK_URL, or RESEND_API_KEY + ALERT_EMAIL_TO)")
        return
    payload = {
        "severity": decision.severity or "high",
        "rule_name": "Posture drop",
        "entity_type": "posture_score",
        "entity_id": snapshot["captured_on"],
        "entity_title": decision.reason,
    }
    try:
        result = asyncio.run(dispatch_all([c["type"] for c in channels], payload))
    except Exception as exc:  # noqa: BLE001
        print(f"DELIVERY_ERROR: {type(exc).__name__}: {exc}")
        return
    for item in result.get("results", []):
        print(f"DELIVERY {item.get('channel')}: {'ok' if item.get('success') else item.get('error')}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write the snapshot and any notification")
    parser.add_argument("--tenant", default=os.environ.get("GDS_TENANT_ID"))
    args = parser.parse_args()
    if not args.tenant:
        print("NO_TENANT: GDS_TENANT_ID is not set, so FORCE RLS would hide every row")
        return 2
    return asyncio.run(run(uuid.UUID(args.tenant), apply=args.apply))


if __name__ == "__main__":
    sys.exit(main())
