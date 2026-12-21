-- m148: teams, and the membership relation the platform lacks. One table, not two, and the difference matters.
--
-- WHY. Organization Management reads an entity named Team and Assignment Rules fills a dropdown from it; no
-- table carried it, so the page said "No teams". Fifteen frontend files reference Team, the largest dead
-- surface in the shipped app.
--
-- WHAT THIS DOES NOT DO: hold the roster. team_api.py already serves TeamMember from `users` joined to
-- `roles` (GET /team/members), with `name` filled from the email because the platform stores no display
-- name. A `team_members` table of people would be a SECOND source of truth for the same humans, and the
-- two would drift the first time someone was deactivated in one place and not the other. So team_members
-- here is a MEMBERSHIP relation - which team a known user belongs to - and it is the thing that does not
-- exist anywhere. The roster stays at GET /team/members.
--
-- TEAMS ARE DECLARED. config/org/teams.json is the registry and ships EMPTY. The data model has no team
-- concept - a role is an access grouping, not an org team - so a team row can only come from a human
-- saying it exists. Deriving teams from roles would put "admin" and "analyst" under a heading that says
-- Teams and tell a reader the org has been modelled when only the permission model has.
--
-- member_count and agent_count count MEMBERSHIPS, not people. Zero therefore means "nobody has been
-- assigned to this team", which is true and different from "the org has nobody in it" - the roster panel
-- beside it shows the real people.
CREATE TABLE IF NOT EXISTS teams (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL,
    name            text NOT NULL,
    team_type       text,
    description     text,
    status          text NOT NULL DEFAULT 'active',
    member_count    integer NOT NULL DEFAULT 0,
    agent_count     integer NOT NULL DEFAULT 0,
    source          text NOT NULL DEFAULT 'declared:config/org/teams.json',
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT teams_status_check CHECK (status IN ('active', 'inactive')),
    CONSTRAINT teams_tenant_name_key UNIQUE (tenant_id, name)
);

-- A membership, not a person. user_id references `users`; role_in_team is the part that is NOT the access
-- role, so a team can say "lead" without granting anything.
CREATE TABLE IF NOT EXISTS team_members (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL,
    team_id         uuid NOT NULL REFERENCES teams (id) ON DELETE CASCADE,
    user_id         uuid NOT NULL,
    role_in_team    text,
    added_by        text,
    added_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT team_members_tenant_team_user_key UNIQUE (tenant_id, team_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_team_members_team ON team_members (tenant_id, team_id);
CREATE INDEX IF NOT EXISTS idx_teams_tenant ON teams (tenant_id, status);

ALTER TABLE teams ENABLE ROW LEVEL SECURITY;
ALTER TABLE teams FORCE ROW LEVEL SECURITY;
ALTER TABLE team_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE team_members FORCE ROW LEVEL SECURITY;

-- NULLIF, not a bare cast: after a session reset current_setting yields an empty string and the cast
-- raises where every other tenant table returns no rows (m108).
DROP POLICY IF EXISTS teams_tenant ON teams;
CREATE POLICY teams_tenant ON teams
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS team_members_tenant ON team_members;
CREATE POLICY team_members_tenant ON team_members
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

COMMENT ON TABLE teams IS
    'Declared org teams from config/org/teams.json. Empty until a human says a team exists; deriving '
    'teams from roles would present an access grouping as an org structure.';
COMMENT ON TABLE team_members IS
    'Membership: which known user belongs to which declared team. NOT the roster - that is GET '
    '/team/members from users joined to roles, and duplicating it here would give the same people two '
    'stores that can disagree.';
