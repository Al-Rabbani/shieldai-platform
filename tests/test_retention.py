"""Guards for the retention build (ISO 27001 8.10).

A deletion job is the most dangerous thing in this repository: it is the only code that destroys data on purpose. These
guards pin the properties that make it safe, and they pin the two traps that already cost cycles in this platform.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOB = ROOT / "scripts/ops/enforce_retention.py"
SEED = ROOT / "config/retention/retention_schedule.sql"
POLICY = ROOT / "docs/security/data-retention-policy.md"
CRON = ROOT / "config/cron/root.crontab"
DEPLOY = ROOT / "scripts/ops/deploy.sh"


def test_every_declared_rule_has_a_window_a_class_a_reason_and_an_authorising_basis():
    seed = SEED.read_text()
    rows = re.findall(r"\(:'tenant'::uuid,\s*'([a-z_]+)',\s*'([a-z_]+)',\s*(\d+),\s*'([a-z]+)',", seed)
    assert len(rows) >= 7, f"expected the declared schedule, found {len(rows)} rule(s)"
    for table, column, days, data_class in rows:
        assert int(days) > 0, f"{table}.{column} has no window"
        assert data_class in {"personal", "operational", "evidence", "intel"}, f"{table} has no valid data class"
    # every rule states who authorised it, and that it is a platform default rather than a management decision
    assert seed.count("'platform_default'") == len(rows)
    assert "'management_approved'" not in seed, "the platform must not record its own window as a management approval"


def test_the_schedule_and_the_policy_document_cannot_drift():
    seed_tables = set(re.findall(r"\(:'tenant'::uuid,\s*'([a-z_]+)'", SEED.read_text()))
    policy = POLICY.read_text()
    missing = sorted(t for t in seed_tables if f"`{t}." not in policy)
    assert not missing, f"these rules are enforced but not stated in the policy document: {missing}"


def test_the_job_rejects_an_identifier_that_is_not_a_plain_sql_name():
    """The table and column names come from a database row. A row is data, never a licence to build any statement."""
    ident = re.search(r'IDENT = re\.compile\(r"(\^.*\$)"\)', JOB.read_text())
    assert ident, "the job no longer validates identifiers"
    pattern = re.compile(ident.group(1))
    for good in ("user_sessions", "expires_at", "audit_events"):
        assert pattern.match(good), good
    for bad in ('users; DROP TABLE x', "users--", "Users", "users x", "schema.users", ""):
        assert not pattern.match(bad), bad


def test_an_unauthorised_rule_is_skipped_before_any_statement_is_built():
    """A rule with no authorising basis must never reach the SQL builder."""
    src = JOB.read_text()
    skip = src.index('if not rule["is_active"] or not rule["authorised_by"]:')
    build = src.index('window = f"now() - interval')
    assert skip < build, "the authorisation check must come before the statement is built"
    assert "skipped: rule has no authorising basis" in src


def test_the_job_validates_against_information_schema_before_deleting():
    src = JOB.read_text()
    assert "information_schema.columns" in src
    assert "table not in columns or column not in columns[table]" in src
    # and it records the run either way, so a refused rule is visible rather than silent
    assert "INSERT INTO retention_runs" in src


def test_a_boolean_is_never_compared_to_t():
    """`|| is_active` renders as "true"/"false", never "t", so comparing to "t" reads every rule as inactive.

    This cost a cycle here and had already cost one elsewhere in the platform; the rules are read as JSON instead.
    """
    src = JOB.read_text()
    assert '== "t"' not in src and "== 't'" not in src
    assert "json_agg" in src and "json.loads" in src


def test_retention_is_scheduled_and_installed():
    assert "enforce_retention.py" in CRON.read_text(), "the job is not scheduled, so the rules are never enforced"
    assert "enforce_retention.py" in DEPLOY.read_text(), "deploy does not install the job its cron line calls"
    assert "20 4 * * *" in CRON.read_text()


def test_the_audit_trail_is_declared_rather_than_exempted():
    """An exempt table is an unmeasured promise; the audit trail gets a real window in years."""
    seed = SEED.read_text()
    audit = re.search(r"'audit_events',\s*'created_at',\s*(\d+)", seed)
    assert audit, "audit_events has no declared window"
    assert int(audit.group(1)) >= 365, "an evidence window shorter than a year cannot cover an audit cycle"

def test_a_dry_run_cannot_overwrite_the_evidence_of_enforcement():
    """A manual --dry-run counts rows and deletes none, so if the collector read it the control would fail with a
    misleading reason (or, worse, pass on numbers nothing enforced). Only real runs count as evidence."""
    src = (ROOT / "scripts/ops/assess_compliance.py").read_text()
    start = src.index("def chk_information_deletion")
    body = src[start:start + 4000]
    assert body.count("AND NOT dry_run") == 2, "the collector must exclude dry runs from both the last run and the total"
