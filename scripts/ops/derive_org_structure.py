#!/opt/gds-os/apps/api/venv/bin/python
"""Write the declared org teams, and recount their memberships. Nothing else.

WHY. Organization Management reads an entity named Team and no table carried it, so the page said "No
teams" over a platform that does hold people. Fifteen frontend files reference Team, which made it the
largest dead surface in the shipped app.

WHAT THIS DELIBERATELY DOES NOT WRITE: the roster. team_api.py already serves TeamMember from `users`
joined to `roles` at GET /team/members, with `name` filled from the email because the platform stores no
display name. A member table here would be a second source of truth for the same humans, and the two would
drift the first time someone was deactivated in one store and not the other. So this script writes teams
and recounts memberships; it never creates a person.

TEAMS ARE DECLARED. config/org/teams.json is the registry and ships empty. The data model has no team
concept - a role is an access grouping, not an org team - so a team exists only because a human said so.
An empty registry means an empty table and a page that says "No teams", which is the truth.

member_count and agent_count count MEMBERSHIPS, so zero means "nobody is assigned", not "the org is empty".

Usage:
    GDS_TENANT_ID=<uuid> python3 scripts/ops/derive_org_structure.py --apply
    GDS_TENANT_ID=<uuid> python3 scripts/ops/derive_org_structure.py          # dry run

TRAP: bind_tenant is transaction-local, so the read and the writes must share one transaction and the
commit comes last. teams and team_members are FORCE RLS, so an unbound run would see nothing and report a
clean, empty org.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, "/opt/gds-os/apps/api")

from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

REGISTRY = Path("/opt/gds-os/config/org/teams.json")

_MEMBERSHIP_SQL = """
SELECT team_id::text AS team_id,
       count(*) FILTER (WHERE true) AS memberships,
       count(*) FILTER (WHERE role_in_team = 'agent') AS agents
FROM team_members
WHERE tenant_id = :tenant
GROUP BY team_id
"""


def load_registry(path: Path = REGISTRY) -> list[dict]:
    """The declared teams. A missing or malformed registry is an error, not an empty org."""
    if not path.exists():
        raise SystemExit(f"NO_REGISTRY: {path} is missing, so no team can be declared")
    data = json.loads(path.read_text(encoding="utf-8"))
    teams = data.get("teams")
    if not isinstance(teams, list):
        raise SystemExit(f"BAD_REGISTRY: {path} has no 'teams' list")
    out, seen = [], set()
    for entry in teams:
        name = (entry.get("name") or "").strip()
        if not name:
            raise SystemExit(f"BAD_REGISTRY: a team entry has no name: {entry!r}")
        if name.lower() in seen:
            raise SystemExit(f"BAD_REGISTRY: team {name!r} is declared twice")
        seen.add(name.lower())
        status = (entry.get("status") or "active").strip().lower()
        if status not in ("active", "inactive"):
            raise SystemExit(f"BAD_REGISTRY: team {name!r} has status {status!r}, not active/inactive")
        out.append({
            "name": name,
            "team_type": (entry.get("team_type") or None),
            "description": (entry.get("description") or None),
            "status": status,
        })
    return out


def plan(declared: list[dict], memberships: dict[str, dict]) -> list[dict]:
    """Pure: the team rows and the counts each should carry, from the registry and the memberships.

    Kept pure so a test can hand it a registry and membership counts and read the decision. Two rules live
    here: a team comes only from a declaration, and a count comes only from a membership row.
    """
    rows = []
    for t in declared:
        counts = memberships.get(t["name"].lower(), {})
        rows.append({
            **t,
            "member_count": int(counts.get("memberships") or 0),
            "agent_count": int(counts.get("agents") or 0),
        })
    return rows


async def run(tenant: uuid.UUID, apply: bool, registry: Path = REGISTRY) -> int:
    declared = load_registry(registry)

    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        raw = (await db.execute(text(_MEMBERSHIP_SQL), {"tenant": str(tenant)})).mappings().all()
        # Keyed by team id here; the join to a name happens in the UPDATE below, so a membership for a team
        # that is not in the registry is counted for that team and not folded into another.
        by_id = {r["team_id"]: {"memberships": r["memberships"], "agents": r["agents"]} for r in raw}

        print(f"declared teams: {len(declared)}  teams holding memberships: {len(by_id)}")

        if not apply:
            for t in declared:
                print(f"  TEAM   {t['name']} ({t['team_type'] or 'untyped'}, {t['status']})")
            print("DRY RUN: nothing written")
            return 0

        for t in declared:
            await db.execute(text(
                """
                INSERT INTO teams (tenant_id, name, team_type, description, status, source)
                VALUES (:tenant, :name, :team_type, :description, :status, 'declared:config/org/teams.json')
                ON CONFLICT ON CONSTRAINT teams_tenant_name_key DO UPDATE SET
                    team_type = EXCLUDED.team_type,
                    description = EXCLUDED.description,
                    status = EXCLUDED.status,
                    updated_at = now()
                """
            ), {"tenant": str(tenant), **t})

        # Counts are recomputed from membership rows every run, so a page can never show a number the
        # table denies.
        await db.execute(text(
            """
            UPDATE teams t
               SET member_count = COALESCE(m.memberships, 0),
                   agent_count  = COALESCE(m.agents, 0),
                   updated_at = now()
              FROM (SELECT team_id,
                           count(*) AS memberships,
                           count(*) FILTER (WHERE role_in_team = 'agent') AS agents
                      FROM team_members WHERE tenant_id = :tenant GROUP BY team_id) m
             WHERE m.team_id = t.id AND t.tenant_id = :tenant
            """
        ), {"tenant": str(tenant)})
        # A team with no memberships left keeps its old counts otherwise; clear those explicitly.
        await db.execute(text(
            """
            UPDATE teams t
               SET member_count = 0, agent_count = 0, updated_at = now()
             WHERE t.tenant_id = :tenant
               AND NOT EXISTS (SELECT 1 FROM team_members m WHERE m.team_id = t.id)
               AND (t.member_count <> 0 OR t.agent_count <> 0)
            """
        ), {"tenant": str(tenant)})

        await db.commit()

    print(f"APPLIED: {len(declared)} teams declared, counts recomputed from memberships")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--registry", default=str(REGISTRY))
    args = parser.parse_args()

    tenant_raw = os.environ.get("GDS_TENANT_ID")
    if not tenant_raw:
        print("NO_TENANT: GDS_TENANT_ID is not set, so no tenant is bound and FORCE RLS would hide every row")
        return 2
    return asyncio.run(run(uuid.UUID(tenant_raw), args.apply, Path(args.registry)))


if __name__ == "__main__":
    raise SystemExit(main())
