"""Guards the Stripe webhook recording path against the RLS trap that broke it.

billing_events carries FORCE row-level security, which binds even the table OWNER. A SECURITY DEFINER
function owned by the application role therefore still runs under the tenant policy, and
INSERT ... RETURNING applies the SELECT policy to the returned row. An event whose tenant cannot be
resolved - a deleted customer, an unknown buyer - is invisible under that SELECT policy, so the insert
was rejected with "new row violates row-level security policy", Stripe saw 500 and retried, and the
event was never stored. That is exactly the case the helper exists to handle.

The fix is a dedicated NOLOGIN BYPASSRLS role owning only those two functions, so the bypass is scoped
and every other table keeps its policy. These assertions are cheap and they fail if someone quietly
drops the migration or reverts the recording path to a direct INSERT.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MIGRATION = REPO / "migrations" / "security_isolation" / "m094_billing_event_definer.sql"
ROUTER = REPO / "apps" / "api" / "gds_api" / "billing" / "router.py"


def test_migration_scopes_the_bypass_to_a_dedicated_role():
    sql = MIGRATION.read_text()
    assert "BYPASSRLS" in sql, "the definer role must bypass RLS or tenant-less events cannot be recorded"
    assert "NOLOGIN" in sql, "the definer role must not be able to log in"
    for fn in ("billing_event_record", "billing_event_mark"):
        assert f"ALTER FUNCTION {fn}" in sql, f"{fn} must be owned by the bypassing role"
        assert "OWNER TO gds_billing_definer" in sql


def test_the_application_role_is_not_given_the_bypass():
    sql = MIGRATION.read_text()
    # Isolation depends on gds staying under RLS; only the two functions may bypass.
    assert "ALTER ROLE gds" not in sql, "the application role must not be altered"
    assert "ALTER TABLE billing_events" not in sql, "the table's policies must not be weakened"


def test_events_are_recorded_through_the_helper_not_a_direct_insert():
    src = ROUTER.read_text()
    assert "billing_event_record(" in src, "the webhook must record through the SECURITY DEFINER helper"
    assert "INSERT INTO billing_events" not in src, (
        "a direct INSERT ... RETURNING hits the SELECT policy and rejects tenant-less events"
    )
