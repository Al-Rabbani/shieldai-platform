"""An autonomous decision must survive the host that made it.

A1 is the layer that acts with no human and no cron entry of its own, so "the platform noticed a
condition and started work by itself" is the most auditable event this product produces. Until now it
was written only to /opt/gds-os/self_initiation_decisions.jsonl: a file on one machine, not
tenant-scoped, not in the database backup, gone with the disk.

audit_events is the platform's own trail - FORCE ROW LEVEL SECURITY, tenant-scoped, already written by
slo_check for a closure no human performed - so each decision now lands there with user_id NULL rather
than attributed to an operator who decided nothing.

  POSITIVE   the record is written, committed, and its id read back
  POSITIVE   the action is namespaced so a query can find autonomous acts alone
  SAFETY     a failed insert returns False and never raises: the mission is the deliverable, the record
             is a control around it
  SAFETY     the intent is recorded BEFORE the action it authorises
  HONESTY    the local mirror says whether the database holds the record, and the measurement counts
             the lines that say it does not - separately from lines written before the trail existed
"""

from __future__ import annotations

import json
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/api"))
sys.path.insert(0, str(ROOT / "scripts/ops"))

import measure_platform as mp  # noqa: E402
import run_self_initiation as runner  # noqa: E402

SOURCE = (ROOT / "apps/api/run_self_initiation.py").read_text()
TENANT = "11111111-1111-1111-1111-111111111111"


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.statements.append((sql, params))
        if "set_config" in sql:
            self.conn.guc = params[0]
        elif "current_setting" in sql:
            self._row = (self.conn.guc,)
        elif "INSERT INTO audit_events" in sql:
            self._row = (self.conn.returned_id,) if self.conn.returned_id else None

    def fetchone(self):
        return self._row


class _Conn:
    def __init__(self, returned_id="aaaaaaaa-0000-0000-0000-000000000001"):
        self.statements: list[tuple[str, object]] = []
        self.commits = 0
        self.guc = None
        self.returned_id = returned_id

    def cursor(self):
        return _Cursor(self)

    def commit(self):
        self.commits += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _install(monkeypatch, conn=None, raises=None):
    conn = conn or _Conn()

    def _connect(dsn):
        if raises:
            raise raises
        return conn

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=_connect))
    return conn


class _Trigger:
    condition_id = "open_critical"
    observation = "6 open critical findings"
    context = {"tenant": "x"}

    @staticmethod
    def as_record():
        return {"condition_id": "open_critical", "observation": "6 open critical findings"}


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

def test_a_decision_is_written_committed_and_its_id_read_back(monkeypatch):
    conn = _install(monkeypatch)
    assert runner.audit_decision(TENANT, _Trigger(), "dispatched", {"mission_id": "m-1"}) is True

    inserts = [s for s in conn.statements if "INSERT INTO audit_events" in s[0]]
    assert len(inserts) == 1
    sql, params = inserts[0]
    assert "RETURNING id" in sql, "an insert that did not land is the same as no insert"
    assert "NULL" in sql.split("VALUES", 1)[1], "an autonomous act has no user to attribute it to"
    tenant, action, detail = params
    assert tenant == TENANT
    assert action == "autonomy.self_initiation.dispatched"
    assert json.loads(detail)["decision"] == {"mission_id": "m-1"}
    assert conn.commits >= 1


def test_the_action_is_namespaced_so_autonomous_acts_can_be_queried_alone(monkeypatch):
    conn = _install(monkeypatch)
    runner.audit_decision(TENANT, _Trigger(), "tripped")
    _, params = [s for s in conn.statements if "INSERT INTO audit_events" in s[0]][0]
    assert params[1].startswith("autonomy.self_initiation.")


def test_the_decision_precedes_the_action_it_authorises():
    """Source order in the loop: tripped and decision are audited before dispatch_mission."""
    body = SOURCE.split("for trig in triggers:", 1)[1]
    first_audit = body.index('audit_decision(tenant_id, trig, "tripped")')
    dispatch = body.index("dispatch_mission(decision.goal")
    assert first_audit < dispatch


# ---------------------------------------------------------------------------
# SAFETY
# ---------------------------------------------------------------------------

def test_a_missing_id_is_a_failure_not_a_success(monkeypatch):
    _install(monkeypatch, _Conn(returned_id=None))
    assert runner.audit_decision(TENANT, _Trigger(), "tripped") is False


def test_a_broken_connection_never_raises_into_the_run(monkeypatch):
    _install(monkeypatch, raises=RuntimeError("no route to host"))
    assert runner.audit_decision(TENANT, _Trigger(), "tripped") is False


def test_a_run_with_audit_gaps_exits_non_zero():
    """The work already happened, so this cannot be fatal - but it must not read as a clean run."""
    assert "return 1 if failures or audit_gaps else 0" in SOURCE


# ---------------------------------------------------------------------------
# HONESTY
# ---------------------------------------------------------------------------

def test_the_local_mirror_says_whether_the_database_holds_the_record(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "DECISION_LOG", str(tmp_path / "decisions.jsonl"))
    runner.record_decision(_Trigger(), "tripped", audit_recorded=False)
    runner.record_decision(_Trigger(), "tripped", audit_recorded=True)
    lines = [json.loads(x) for x in (tmp_path / "decisions.jsonl").read_text().splitlines()]
    assert [x["audit_recorded"] for x in lines] == [False, True]


def test_the_measurement_counts_unrecorded_and_preaudit_decisions_separately(tmp_path):
    log = tmp_path / "decisions.jsonl"
    log.write_text("\n".join([
        json.dumps({"outcome": "tripped", "audit_recorded": True}),
        json.dumps({"outcome": "dispatched", "audit_recorded": False}),
        json.dumps({"outcome": "dispatched"}),  # written before the trail existed
        "{not json",
    ]) + "\n")
    report = mp.autonomy_report(tmp_path / "none.json", log, tmp_path / "none-store.json", mp.CRONTAB)

    assert report["self_initiation"]["decision_log_lines"] == 4
    assert report["self_initiation"]["decisions_unrecorded"] == 1
    assert report["self_initiation"]["decisions_preaudit"] == 1, (
        "a line with no flag predates the trail; it is not the same admission as a failed write")

    line = mp._autonomy_line(report)
    assert "NOT in audit_events" in line
    assert "predate the audit trail" in line
