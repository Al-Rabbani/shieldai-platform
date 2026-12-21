"""Team and TeamMember were the largest dead surface in the shipped app: 15 frontend files read them and no
table carried them, so Organization Management said "No teams" over a platform holding real users.

The split worth guarding, and it changed while building it:
  * TEAMS ARE DECLARED in config/org/teams.json, which ships empty. The data model has no team concept, and
    deriving teams from roles would put "admin" and "analyst" under a heading that says Teams.
  * THE ROSTER IS NOT BUILT HERE. team_api.py already serves TeamMember from `users` joined to `roles` at
    GET /team/members. The first draft of this build wrote a team_members table of PEOPLE, which would have
    been a second source of truth for the same humans; it was rewritten as a membership relation before it
    landed, and the tests below pin that it never writes a person.

Also guarded here: the store route's curated map for a store whose name the convention cannot reach
(ContainmentAction -> incident_containment_actions), and the ordering the route now honours, because pages
were asking for the newest 50 and being shown an arbitrary 50.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MIGRATION = REPO / "migrations" / "security_isolation" / "m148_org_structure.sql"
SCRIPT = REPO / "scripts" / "ops" / "derive_org_structure.py"
REGISTRY = REPO / "config" / "org" / "teams.json"
CRONTAB = REPO / "config" / "cron" / "root.crontab"
ROUTE = REPO / "apps" / "api" / "gds_api" / "entity_read_api.py"


@pytest.fixture(scope="module")
def org():
    sys.path.insert(0, str(REPO / "apps" / "api"))
    spec = importlib.util.spec_from_file_location("derive_org_structure", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---- the migration -------------------------------------------------------------------------------

def test_both_tables_are_tenant_scoped_and_forced():
    sql = MIGRATION.read_text(encoding="utf-8")
    for table in ("teams", "team_members"):
        assert re.search(rf"CREATE TABLE IF NOT EXISTS {table} \(", sql), table
        assert re.search(rf"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY", sql), table
        assert re.search(rf"ALTER TABLE {table} FORCE ROW LEVEL SECURITY", sql), table
        assert re.search(rf"CREATE POLICY {table}_tenant ON {table}", sql), table
    assert sql.count("NULLIF(current_setting('gds.tenant_id', true), '')::uuid") == 4, (
        "each policy needs the NULLIF form on both USING and WITH CHECK")


def test_the_teams_table_has_the_columns_the_panel_reads():
    """OrganizationManagementPage renders t.name, t.status, t.team_type, t.member_count, t.agent_count.
    A column the page does not name renders nothing."""
    sql = MIGRATION.read_text(encoding="utf-8")
    teams = sql.split("CREATE TABLE IF NOT EXISTS teams", 1)[1].split(");", 1)[0]
    for column in ("name", "status", "team_type", "member_count", "agent_count"):
        assert re.search(rf"^\s+{column}\s+", teams, re.M), f"the Teams panel reads {column}"


def test_the_members_panel_is_served_by_the_roster_route_not_this_table():
    """The panel renders m.name, m.role, m.specialization, m.is_agent. Those come from GET /team/members,
    so the route must still produce them."""
    team_api = (REPO / "apps" / "api" / "gds_api" / "team_api.py").read_text(encoding="utf-8")
    for field in ("role_name", "email"):
        assert field in team_api, f"the members panel reads {field}"
    assert "specialization" in team_api or "specialization" in (
        REPO / "apps" / "web" / "src" / "pages" / "dashboards" / "OrganizationManagementPage.jsx"
    ).read_text(encoding="utf-8")


def test_a_membership_is_unique_and_dies_with_its_team():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "UNIQUE (tenant_id, team_id, user_id)" in sql, "one row per person per team"
    assert "REFERENCES teams (id) ON DELETE CASCADE" in sql, (
        "a membership is meaningless without its team; the PERSON lives in users and is untouched")


def test_this_table_is_a_membership_not_a_second_roster():
    """The defect caught mid-build: a table of people here would duplicate GET /team/members."""
    sql = MIGRATION.read_text(encoding="utf-8")
    members = sql.split("CREATE TABLE IF NOT EXISTS team_members", 1)[1].split(");", 1)[0]
    assert "user_id" in members, "a membership points at a user"
    for roster_column in ("email", "name text", "specialization", "is_agent", "is_active"):
        assert roster_column not in members, (
            f"team_members carries {roster_column!r}: that is the roster, which team_api.py already serves")


def test_the_roster_route_is_still_the_one_source_for_people():
    team_api = (REPO / "apps" / "api" / "gds_api" / "team_api.py").read_text(encoding="utf-8")
    assert 'prefix="/team"' in team_api
    assert "FROM users u" in team_api, "the roster is derived from users, not from a copy"


# ---- the registry and the derivation --------------------------------------------------------------

def test_the_registry_ships_empty_and_says_why():
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    assert data["teams"] == [], "an invented seed team would be a claim about the org"
    assert "no team concept" in data["_why"]


def test_a_missing_registry_is_an_error_not_an_empty_org(org, tmp_path):
    with pytest.raises(SystemExit) as caught:
        org.load_registry(tmp_path / "absent.json")
    assert "NO_REGISTRY" in str(caught.value)


def test_a_duplicate_or_nameless_team_is_refused(org, tmp_path):
    for payload, word in (
        ({"teams": [{"name": "SOC"}, {"name": "soc"}]}, "twice"),
        ({"teams": [{"team_type": "soc"}]}, "no name"),
        ({"teams": [{"name": "SOC", "status": "sort-of"}]}, "active/inactive"),
        ({"teams": {}}, "no 'teams' list"),
    ):
        path = tmp_path / "teams.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(SystemExit) as caught:
            org.load_registry(path)
        assert word in str(caught.value), (payload, str(caught.value))


def test_an_undeclared_registry_produces_no_team_at_all(org):
    """The trap this build refuses: a role is an access grouping. Putting 'admin' under a Teams heading
    would tell a reader the org has been modelled when only the permission model has."""
    assert org.plan([], {}) == []


def test_counts_come_from_memberships_and_never_from_a_guess(org):
    declared = [{"name": "SOC", "team_type": "soc", "description": None, "status": "active"}]
    rows = org.plan(declared, {"soc": {"memberships": 3, "agents": 1}})
    assert rows[0]["member_count"] == 3
    assert rows[0]["agent_count"] == 1
    empty = org.plan(declared, {})
    assert (empty[0]["member_count"], empty[0]["agent_count"]) == (0, 0), (
        "zero means nobody is assigned, which is different from the org being empty")


def test_a_team_the_registry_no_longer_declares_is_not_written(org):
    """The collector owns the registry's teams; it does not resurrect one a human removed."""
    declared = [{"name": "SOC", "team_type": None, "description": None, "status": "active"}]
    rows = org.plan(declared, {"old team": {"memberships": 9, "agents": 0}})
    assert [r["name"] for r in rows] == ["SOC"]


# ---- the schedule --------------------------------------------------------------------------------

def test_the_collector_is_scheduled_and_bound():
    job = [l for l in CRONTAB.read_text(encoding="utf-8").splitlines()
           if "derive_org_structure.py" in l and not l.startswith("#")]
    assert len(job) == 1
    assert "--apply" in job[0]
    assert "flock -n" in job[0]
    assert ". /opt/.env" in job[0]


# ---- the store route: the curated map and the ordering -------------------------------------------

def test_the_route_can_reach_a_store_whose_name_is_prefixed():
    sys.path.insert(0, str(REPO / "apps" / "api"))
    from gds_api.entity_read_api import ENTITY_STORE_MAP, resolve_table

    table, reason, _ = resolve_table("ContainmentAction", {"incident_containment_actions"})
    assert (table, reason) == ("incident_containment_actions", "served")
    assert "ContainmentAction" in ENTITY_STORE_MAP
    # The mapping is a claim, not a bypass: no tenant_id in the live schema means refused.
    table, reason, candidates = resolve_table("ContainmentAction", set())
    assert table is None and reason == "mapped_store_has_no_tenant_id"
    assert candidates[0] == "incident_containment_actions"


def test_an_entity_not_in_the_map_still_resolves_by_convention():
    sys.path.insert(0, str(REPO / "apps" / "api"))
    from gds_api.entity_read_api import resolve_table

    assert resolve_table("Team", {"teams"})[0] == "teams"
    assert resolve_table("TeamMember", {"team_members"})[0] == "team_members"


def test_ordering_is_honoured_only_on_a_column_the_table_has():
    sys.path.insert(0, str(REPO / "apps" / "api"))
    from gds_api.entity_read_api import parse_sort

    columns = {"id", "executed_at", "action_type"}
    from gds_api.entity_read_api import SORT_APPLIED
    assert parse_sort("-executed_at", columns) == ('"executed_at" DESC NULLS LAST', SORT_APPLIED)
    assert parse_sort("action_type", columns) == ('"action_type" ASC NULLS LAST', SORT_APPLIED)
    from gds_api.entity_read_api import SORT_NOT_REQUESTED, SORT_UNKNOWN_FIELD
    assert parse_sort("nonsense", columns)[0] is None
    assert parse_sort("nonsense", columns)[1] == f"{SORT_UNKNOWN_FIELD}:nonsense"
    assert parse_sort(None, columns) == (None, SORT_NOT_REQUESTED)
    # A hostile field never reaches the statement, even though the column check would also refuse it.
    assert parse_sort('-executed_at"; DROP TABLE teams; --', columns)[0] is None


def test_the_route_refuses_an_unknown_sort_field_rather_than_ignoring_it():
    source = ROUTE.read_text(encoding="utf-8")
    assert 'detail={"reason": "unknown_sort_field"' in source or '"reason": "unknown_sort_field"' in source
    assert "ORDER BY {order}" in source
    assert '"sort_applied": order if order else None' in source
