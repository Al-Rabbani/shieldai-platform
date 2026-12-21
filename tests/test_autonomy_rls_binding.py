"""A1's runner must bind the tenant before it measures, and must name columns that exist.

Two defects were live in apps/api/run_self_initiation.py, and both shared a shape: the failure was
silent and looked like good news.

  1. NO TENANT BIND. RLS reads gds.tenant_id (migrations/security_isolation/044: an unbound session
     reads nothing on all 73 tenant tables) and authorized_targets, pentest_authorizations and
     pentest_agent_runs are FORCE ROW LEVEL SECURITY. The runner connected with DATABASE_URL and never
     set the GUC, so A2's scope and the candidate evidence were ALWAYS empty - reported to the
     decision layer as "no authorised scope", which reads like a configuration gap, while an active
     authorisation for api.globaldigitalsecurity.io sat in the table the runner could not see.

  2. A COLUMN THAT DOES NOT EXIST. The silent_scanners query filtered on `paused`; scan_schedules has
     status varchar(20) CHECK (status IN ('active','paused','error')). The query raised on every run,
     the honesty rule omitted the field, and the condition could never fire.

  POSITIVE   the bind sets gds.tenant_id and reads it back
  SAFETY     a bind that does not take refuses the run instead of measuring blind
  SAFETY     the bind happens before the first collector, not after
  SAFETY     the silent_scanners query names only columns scan_schedules actually has
  SAFETY     every terminal finding state is excluded, so a finished critical is not "open"
  SAFETY     no DSN-connected script reads a FORCE-RLS table without binding the tenant
"""

from __future__ import annotations

import pathlib
import re
import sys
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "apps/api"))

import run_self_initiation as runner  # noqa: E402
from gds_api.finding_lifecycle import FindingStatus  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "migrations/security_isolation"


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.statements.append((sql, params))
        self.conn.last_sql = sql

    def fetchone(self):
        if "current_setting" in self.conn.last_sql:
            return (self.conn.readback,)
        return (0,)


class FakeConn:
    """Enough of a psycopg connection to watch what the runner does to it."""

    def __init__(self, readback="11111111-1111-1111-1111-111111111111"):
        self.statements = []
        self.committed = 0
        self.readback = readback
        self.last_sql = ""

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.committed += 1

    def close(self):
        pass


TENANT = "11111111-1111-1111-1111-111111111111"


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

def test_the_bind_sets_the_guc_and_reads_it_back():
    conn = FakeConn()
    assert runner.bind_tenant(conn, TENANT) == TENANT

    set_call = conn.statements[0]
    assert "set_config" in set_call[0]
    assert "gds.tenant_id" in set_call[0]
    assert set_call[1] == (TENANT,), "the tenant must travel as a parameter, never interpolated"
    assert conn.committed >= 1, "a session-level bind must be committed before it is relied on"


# ---------------------------------------------------------------------------
# SAFETY
# ---------------------------------------------------------------------------

def test_a_bind_that_does_not_take_refuses_the_run():
    conn = FakeConn(readback=None)
    with pytest.raises(RuntimeError) as exc:
        runner.bind_tenant(conn, TENANT)
    assert "reads back as" in str(exc.value)


def test_main_measures_nothing_when_the_bind_fails(monkeypatch):
    conn = FakeConn(readback="")
    monkeypatch.setattr(runner, "get_env", lambda key: {
        "BRIDGE_API_KEY": "k", "GDS_TENANT_ID": TENANT, "DATABASE_URL": "postgresql://x/y"}.get(key))
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda dsn: conn))

    measured = []
    monkeypatch.setattr(runner, "collect_measured_state",
                        lambda c, t: measured.append(t) or {"open_critical": 99})

    assert runner.main() == 1, "a blind session must exit non-zero, not report a clean estate"
    assert measured == [], "no collector may run on an unbound connection"


def test_the_bind_happens_before_the_first_collector():
    source = (ROOT / "apps/api/run_self_initiation.py").read_text()
    code = [line for line in source.splitlines() if not line.strip().startswith("#")]
    body = "\n".join(code)
    # The call sites in main(), not the def lines: the definitions necessarily sit above main.
    bind_at = body.index("bind_tenant(conn, tenant_id)")
    first_collector = min(body.index(name) for name in
                          ("measured = collect_measured_state(",
                           "scope, scope_notes = collect_scope(",
                           "candidates = collect_candidates("))
    assert bind_at < first_collector, "the bind must precede every read"


def test_the_silent_scanners_query_names_only_real_columns():
    table_sql = (MIGRATIONS / "013_monitoring_schedules.sql").read_text()
    block = table_sql.split("CREATE TABLE IF NOT EXISTS scan_schedules (", 1)[1].split(");", 1)[0]
    columns = set(re.findall(r"^\s{4}([a-z_]+)\s+[a-z]", block, re.M))
    assert {"status", "next_run_at", "tenant_id"} <= columns, columns

    source = (ROOT / "apps/api/run_self_initiation.py").read_text()
    query = source.split('"silent_scanners": (', 1)[1].split("),", 1)[0]
    keywords = {"scan_schedules", "select", "count", "from", "where", "and", "not", "in", "is", "null", "now",
                "order", "by", "case", "when", "then", "else", "end", "desc", "limit", "as",
                "true", "false", "status", "active"}
    named = {token for token in re.findall(r"\b([a-z_]{3,})\b", query) if token not in keywords}
    unknown = named - columns
    assert not unknown, f"the query names columns scan_schedules does not have: {sorted(unknown)}"
    assert "paused" not in query, "`paused` is a status VALUE, not a column"


def test_every_terminal_finding_state_is_excluded():
    """A remediated, closed or rejected critical is not open, or A1 trips on finished work forever."""
    terminal = {FindingStatus.REJECTED, FindingStatus.ACCEPTED_RISK,
                FindingStatus.REMEDIATED, FindingStatus.CLOSED}
    excluded = {word.strip().strip("'") for word in runner.TERMINAL_STATUSES.strip("()").split(",")}
    assert terminal <= excluded, f"missing from the exclusion list: {terminal - excluded}"


def test_no_dsn_connected_script_reads_a_forced_table_without_binding():
    """The unbound-RLS trap has now been found five times; this is the class guard."""
    forced = set()
    for path in MIGRATIONS.glob("*.sql"):
        forced |= set(re.findall(r"ALTER TABLE (\w+) FORCE ROW LEVEL SECURITY", path.read_text()))

    offenders = []
    candidates = sorted(list((ROOT / "apps/api").glob("*.py"))
                        + list((ROOT / "scripts/ops").glob("*.py")))
    for path in candidates:
        source = path.read_text(errors="ignore")
        if not re.search(r"psycopg2?\.connect\(", source):
            continue
        # A peer-socket connection ("dbname=gds_os") authenticates as the local superuser, which
        # bypasses RLS entirely. Those scripts do not need a bind and are not the trap.
        if re.search(r'connect\(\s*"dbname=', source):
            continue
        if "gds.tenant_id" in source or "bind_tenant" in source or "use_tenant" in source:
            continue
        if any(re.search(rf"\b{table}\b", source) for table in forced):
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, f"reads a FORCE-RLS table on an unbound DSN connection: {offenders}"
