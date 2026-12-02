#!/opt/gds-os/apps/api/venv/bin/python
"""Run the unattended pentest schedule once.

    ./run_scheduled_engagement.py             # decide and print, touch nothing
    ./run_scheduled_engagement.py --apply     # decide and engage

The dry run is the real decision: same ranking, same cooldown, same refusals. The only difference
is the call that starts a tool, which is why the printed plan can be trusted as a forecast.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid

sys.path.insert(0, "/opt/gds-os/apps/api")

from sqlalchemy import text

from gds_api.db import async_session_factory
from gds_api.pentest import engagement_scheduler
from gds_api.scan_schedules import schedule_name, stamp_schedule, tools_from_task_refs
from gds_api.tenant_binding import use_tenant


async def _stamp_estate_sweeps(tenant: uuid.UUID, results: list[dict]) -> list[str]:
    """Record the per-tool estate sweeps this engagement actually ran.

    Only tools that really executed are stamped, and only against rows that already exist: stamp_schedule upserts,
    so stamping a name with no row would INVENT a scanner the platform never registered. The row's own interval is
    passed through rather than a default, because the upsert advances next_run_at from the interval it is given.
    """
    run_ids = [r.get("run_id") for r in results if r.get("run_id") and not r.get("error")]
    if not run_ids:
        return []

    stamped: list[str] = []
    async with async_session_factory() as db:
        existing = (
            await db.execute(
                text("SELECT name, interval_minutes FROM scan_schedules WHERE monitor_type = 'estate_sweep'")
            )
        ).all()
        intervals = {r.name: r.interval_minutes for r in existing}

        refs: list[str] = []
        for run_id in run_ids:
            # pentest_task_runs has no tool column; the reference is the only place it is recorded.
            refs.extend(
                (
                    await db.execute(
                        text("SELECT task_ref FROM pentest_task_runs WHERE task_ref LIKE :pattern"),
                        {"pattern": f"agent-{str(run_id)[:8]}-%"},
                    )
                ).scalars().all()
            )
        tools = tools_from_task_refs(refs)

        for tool in sorted(tools):
            name = schedule_name(tool)
            if name not in intervals:
                continue
            await stamp_schedule(db, str(tenant), name, "estate_sweep", intervals[name])
            stamped.append(name)
        await db.commit()
    return stamped


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true",
                        help="actually engage; without it the plan is printed and nothing runs")
    parser.add_argument("--max", type=int, default=engagement_scheduler.DEFAULT_MAX_ENGAGEMENTS,
                        help="engagements in this run (default 1)")
    parser.add_argument("--cooldown-hours", type=float,
                        default=engagement_scheduler.DEFAULT_COOLDOWN_HOURS)
    parser.add_argument("--max-steps", type=int, default=None,
                        help="cap the agent's steps for this run")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    tenant = uuid.UUID(os.environ["GDS_TENANT_ID"])
    # THE TENANT MUST BE BOUND OR EVERY READ RETURNS NOTHING. authorized_targets and pentest_agent_runs
    # are FORCE RLS, so an unbound session sees zero rows and the scheduler reports "nothing the
    # platform is permitted to test" against a tenant that has five active targets. Measured exactly
    # that on the first dry run.
    with use_tenant(str(tenant)):
        async with async_session_factory() as db:
            result = await engagement_scheduler.run_scheduled(
                db, tenant_id=tenant, max_engagements=args.max,
                cooldown_hours=args.cooldown_hours, apply=args.apply,
                max_steps=args.max_steps)
        # Inside the binding: scan_schedules is FORCE RLS, so a stamp written after the block would see no rows and
        # silently record nothing, which is the defect this change exists to remove.
        stamped = await _stamp_estate_sweeps(tenant, result["results"]) if result.get("applied") else []

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        plan = result["plan"]
        print(f"{'APPLIED' if result['applied'] else 'DRY RUN'} "
              f"(cooldown {plan['cooldown_hours']:g}h, cap {plan['max_engagements']})")
        if plan.get("reason"):
            print(f"  nothing to do: {plan['reason']}")
        for item in result.get("reaped") or []:
            print(f"  reaped  {item['target']} (abandoned since {item['started_at']})")
        for item in plan.get("running") or []:
            print(f"  already running: {item['target']} since {item['started_at']}")
        for item in plan["engage"]:
            when = item["last_engaged_hours_ago"]
            seen = "never engaged" if when is None else f"last engaged {when}h ago"
            print(f"  ENGAGE {item['target']} score {item['score']} ({seen})")
        for item in plan["skipped"]:
            print(f"  skip   {item['target']}: {item['reason']}")
        for run in result["results"]:
            if run.get("error"):
                print(f"  -> {run['target']} ERROR {run['error'][:120]}")
            else:
                print(f"  -> {run['target']} {run['status']} stop={run['stop_reason']} "
                      f"steps={run['steps']} findings={run['findings_created']} "
                      f"triaged={run['triaged']} actions={run['actions_measured']}")
        for name in stamped:
            print(f"  stamped {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
