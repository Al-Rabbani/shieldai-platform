#!/usr/bin/env python3
"""A1 — self-initiation runner.

Replaces "cron says it is due" with "a measured condition tripped".

    measure  ->  decide  ->  record  ->  dispatch  ->  poll

The decision itself lives in conditions.py and is a pure function. This file is
the only part that touches PostgreSQL and the network, and it does exactly two
things: read measured state, and start a mission when the decision says so.

HONESTY RULE: if a measurement cannot be taken (table missing, column missing,
query error), the field is OMITTED from the measured dict rather than defaulted
to zero. A condition whose field is absent cannot fire, so a broken measurement
silences a condition instead of inventing a clean bill of health.

Run from cron every 5 minutes:

    */5 * * * * /opt/gds-os/apps/api/venv/bin/python /opt/gds-os/apps/api/run_self_initiation.py

No randomness. No simulation. Every decision records the observation that caused it.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))

from gds_api.autonomy import DEFAULT_CONDITIONS, ScopeEntry, evaluate, normalise_host  # noqa: E402
from gds_api.autonomy import objective_dispatch  # noqa: E402
from gds_api.autonomy.objective_dispatch import DispatchDecision  # noqa: E402
from gds_api.autonomy.objective_proposer import propose as ask_proposer  # noqa: E402
from gds_api.reasoning.prompts import AGENT_REGISTRY  # noqa: E402

API_URL = "http://127.0.0.1:8000"
STATE_PATH = "/opt/gds-os/self_initiation_state.json"
DECISION_LOG = "/opt/gds-os/self_initiation_decisions.jsonl"
ENV_PATH = "/opt/.env"
POLL_INTERVAL_SECONDS = 10
MISSION_TIMEOUT_SECONDS = 600

# A2's proposer. Named once so the decision log records which model chose the objective.
PROPOSER_MODEL = "gpt-4.1"
CANDIDATE_LIMIT = 25

# What counts as NOT still open, as the union of what the writers in this repository actually record.
#
# finding_lifecycle.FindingStatus is the authoritative 15-state vocabulary and REJECTED, ACCEPTED_RISK,
# REMEDIATED and CLOSED are terminal in it. Two of the three words previously listed here - 'resolved'
# and 'false_positive' - are not finding states at all, and the three terminal states that matter most
# were missing. So a critical finding that had been remediated, closed or rejected was still counted as
# open: A1 would trip on it forever and dispatch missions about work already finished. The non-enum
# words stay in the list because other producers in this repo write them ('closed' by trivy_container,
# 'resolved' and 'false_positive' in existing filters), and a count that means "still open" has to hold
# across every writer of that column.
TERMINAL_STATUSES = ("('closed', 'remediated', 'rejected', 'accepted_risk', 'false_positive', "
                     "'resolved', 'fixed')")


# ---------------------------------------------------------------------------
# measured state
# ---------------------------------------------------------------------------

def bind_tenant(conn, tenant_id: str) -> str:
    """Bind the tenant onto this connection, or refuse to measure.

    RLS reads gds.tenant_id, and migrations/security_isolation/044 states the consequence plainly: an
    unbound session reads nothing on every one of the 73 tenant tables. authorized_targets,
    pentest_authorizations and pentest_agent_runs are all FORCE ROW LEVEL SECURITY.

    This runner connected with DATABASE_URL (role 'gds', which owns those tables) and never set the
    GUC, so every read of those three returned zero rows while the query itself succeeded. That is the
    worst shape of the failure: A2's scope was always empty and the candidate evidence always empty,
    which the decision layer reported as "no authorised scope" - a configuration story - when in fact
    api.globaldigitalsecurity.io was authorised and the runner was blind to it. A1 would have run the
    static goal every fifteen minutes for as long as the host lived, with a healthy-looking log.

    The value is read back, because a bind that silently did not take is the same blind read.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('gds.tenant_id', %s, false)", (str(tenant_id),))
        cur.execute("SELECT nullif(current_setting('gds.tenant_id', true), '')")
        row = cur.fetchone()
    conn.commit()
    got = str(row[0]) if row and row[0] else ""
    if got != str(tenant_id):
        raise RuntimeError(f"gds.tenant_id reads back as {got!r} after binding {tenant_id!r}")
    return got


def collect_measured_state(conn, tenant_id: str) -> dict:
    """Read the conditions' inputs. Omit anything that cannot be measured."""
    measured: dict = {}

    queries = {
        "open_critical": (
            "SELECT count(*) FROM findings "
            "WHERE tenant_id = %s AND severity = 'critical' "
            f"AND status NOT IN {TERMINAL_STATUSES}"
        ),
        "kev_open": (
            "SELECT count(*) FROM findings "
            "WHERE tenant_id = %s AND kev_listed = true "
            f"AND status NOT IN {TERMINAL_STATUSES}"
        ),
        # `paused` IS NOT A COLUMN. scan_schedules carries status varchar(20) with
        # CHECK (status IN ('active','paused','error')) (migrations/security_isolation/013), so this
        # query raised `column "paused" does not exist` on every run, the honesty rule below omitted the
        # field, and the silent_scanners condition could therefore NEVER fire. A condition that cannot
        # fire is indistinguishable from a clean estate.
        "silent_scanners": (
            "SELECT count(*) FROM scan_schedules "
            "WHERE tenant_id = %s AND status = 'active' "
            "AND next_run_at IS NOT NULL AND next_run_at < now()"
        ),
    }

    for field, sql in queries.items():
        try:
            with conn.cursor() as cur:
                if "%s" in sql:
                    cur.execute(sql, (tenant_id,))
                else:
                    cur.execute(sql)
                row = cur.fetchone()
            measured[field] = int(row[0]) if row else 0
        except Exception as exc:  # noqa: BLE001 - deliberate: omit, never default
            print(f"  measurement unavailable: {field}: {exc}", flush=True)

    return measured


# ---------------------------------------------------------------------------
# transport (same shape as run_autonomous_missions.py)
# ---------------------------------------------------------------------------

def http_json(method, path, body=None, key=None):
    req = urllib.request.Request(
        API_URL + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode() or "null")
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode()[:300]
        except Exception:
            detail = ""
        return {"__http_error__": e.code, "detail": detail}
    except Exception as e:  # noqa: BLE001
        return {"__error__": str(e)}


def get_env(key_name: str):
    try:
        with open(ENV_PATH) as f:
            for line in f:
                if line.startswith(key_name + "="):
                    return line.strip().split("=", 1)[1].strip().strip("'").strip('"')
    except OSError:
        return None
    return None


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def record_decision(trigger, outcome: str, extra: dict | None = None,
                    audit_recorded: bool | None = None) -> None:
    """Append the decision and the observation that caused it. Never rewritten.

    This file is a LOCAL MIRROR. It lives under /opt on one host, it is not tenant-scoped, it is not in
    the database backup, and it is gone with the machine. audit_decision() below is the record that
    survives; `audit_recorded` on each line says whether this decision also reached it, so the file can
    never imply that the database holds something it does not.
    """
    line = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "outcome": outcome,
        **trigger.as_record(),
    }
    if extra:
        line["decision"] = extra
    if audit_recorded is not None:
        line["audit_recorded"] = audit_recorded
    with open(DECISION_LOG, "a") as f:
        f.write(json.dumps(line) + "\n")


def audit_decision(tenant_id: str, trigger, outcome: str, extra: dict | None = None) -> bool:
    """Write the decision to audit_events: tenant-scoped, FORCE RLS, inside the database backup.

    WHY THIS EXISTS. A1 is the layer that acts with no human and no cron entry of its own, so "the
    platform noticed a condition and started work by itself" is the single most auditable event this
    product produces - and until now it was recorded only in a JSONL file on one host. audit_events is
    the platform's own trail (FORCE ROW LEVEL SECURITY, written by slo_check for a closure no human
    performed), so an autonomous decision belongs there with user_id NULL rather than attributed to an
    operator who decided nothing.

    FAILURE IS LOUD AND NOT FATAL. The mission is the deliverable and this is a control around it, so a
    failed insert returns False and the caller records that in the decision log rather than aborting a
    run that has already tripped a condition. What must never happen is a silent success: the insert is
    committed and its id read back, because an insert that did not land is the same as no insert.

    ORDER MATTERS: the caller writes this BEFORE dispatching, so the intent is on the record before the
    action it authorises.
    """
    payload = {
        "condition": getattr(trigger, "condition_id", None),
        "observation": getattr(trigger, "observation", None),
        "trigger_context": getattr(trigger, "context", None),
    }
    if extra:
        payload["decision"] = extra

    try:
        import psycopg

        dsn = get_env("DATABASE_URL") or get_env("POSTGRES_DSN")
        with psycopg.connect(dsn) as conn:
            bind_tenant(conn, tenant_id)
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_events (id, tenant_id, user_id, action, detail, created_at) "
                    "VALUES (gen_random_uuid(), %s, NULL, %s, CAST(%s AS jsonb), now()) "
                    "RETURNING id",
                    (tenant_id, f"autonomy.self_initiation.{outcome}", json.dumps(payload)),
                )
                row = cur.fetchone()
            conn.commit()
        if not row:
            print(f"  AUDIT: the {outcome} record was not written (no id returned)", flush=True)
            return False
        return True
    except Exception as exc:  # noqa: BLE001 - a control that breaks the run is worse than a loud gap
        print(f"  AUDIT: could not record the {outcome} decision: {type(exc).__name__}: {exc}",
              flush=True)
        return False


# ---------------------------------------------------------------------------
# A2 — WHAT to investigate, chosen inside the authorised scope
# ---------------------------------------------------------------------------

def _as_aware(value):
    """A timestamptz arrives aware from psycopg; a naive one would break the window check."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def collect_scope(conn, tenant_id: str) -> tuple[list, list[str]]:
    """Every target the platform is currently authorised to investigate.

    Two explicit sources, and no third:

      1. pentest_authorizations rows that are active AND inside their window, with
         targets_in_scope expanded and targets_excluded removed. This is the same
         table and the same rules the pentest executor uses, so A2 cannot widen what
         the platform is allowed to touch.
      2. GDS_PLATFORM_SCOPE in /opt/.env: the operator's own hosts, declared by hand.
         Declaring them is an act by the owner, not an inference by this script.

    If the table cannot be read the scope is EMPTY and the reason is returned. An
    unreadable authorisation is not a licence to investigate.
    """
    entries: list[ScopeEntry] = []
    notes: list[str] = []

    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT targets_in_scope, targets_excluded, status, authorized_from, authorized_until "
                "FROM pentest_authorizations "
                "WHERE tenant_id = %s AND status = 'active' "
                "AND authorized_from <= now() AND authorized_until >= now()",
                (tenant_id,),
            )
            rows = cur.fetchall()
    except Exception as exc:  # noqa: BLE001 - deliberate: omit, never default
        notes.append(f"pentest authorisations unavailable: {exc}")
        rows = []

    for targets, excluded, status, a_from, a_until in rows:
        blocked = {normalise_host(str(t)) for t in (excluded or [])}
        for target in (targets or []):
            host = normalise_host(str(target))
            if not host or host in blocked:
                continue
            entries.append(ScopeEntry(
                host=host,
                status=str(status),
                authorized_from=_as_aware(a_from),
                authorized_until=_as_aware(a_until),
            ))

    for declared in (get_env("GDS_PLATFORM_SCOPE") or "").split(","):
        host = normalise_host(declared)
        if host:
            entries.append(ScopeEntry(
                host=host,
                status="active",
                authorized_from=datetime(1970, 1, 1, tzinfo=timezone.utc),
                authorized_until=datetime(2100, 1, 1, tzinfo=timezone.utc),
            ))

    seen: set[str] = set()
    unique: list[ScopeEntry] = []
    for entry in entries:
        if entry.host not in seen:
            seen.add(entry.host)
            unique.append(entry)
    return unique, notes


def collect_candidates(conn, tenant_id: str, limit: int = CANDIDATE_LIMIT) -> list[dict]:
    """The open findings a proposal may cite as its evidence. Omit, never default."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id::text, severity, status, title, source, cve, kev_listed "
                "FROM findings "
                f"WHERE tenant_id = %s AND status NOT IN {TERMINAL_STATUSES} "
                "ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
                "WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END, created_at DESC "
                "LIMIT %s",
                (tenant_id, limit),
            )
            rows = cur.fetchall()
    except Exception as exc:  # noqa: BLE001
        print(f"  candidate evidence unavailable: {exc}", flush=True)
        return []

    return [
        {
            "id": r[0], "severity": r[1], "status": r[2], "title": r[3],
            "source": r[4], "cve": r[5], "kev_listed": bool(r[6]),
        }
        for r in rows
    ]


async def _ask_proposer(measured: dict, scope_hosts: list, candidates: list,
                        tenant_id: str | None = None) -> dict:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=get_env("OPENAI_API_KEY"))
    # The tenant travels with the call so the proposer's own spend lands in cost_records.
    return await ask_proposer(client, PROPOSER_MODEL, measured, scope_hosts, candidates,
                              tenant_id=tenant_id)


def choose_objective(trigger, measured: dict, scope: list, candidates: list,
                     tenant_id: str | None = None) -> DispatchDecision:
    """Consult A2 for one trigger. Never raises: an outage is a fallback, not a crash.

    Note what is NOT here: any fallback from a gate refusal. decide() answers skip for a
    refusal and this function returns it unchanged, because "the target is not authorised"
    must never be followed by running something else anyway.
    """
    if not scope:
        return objective_dispatch.unavailable(
            "no authorised target to investigate (no active pentest authorisation and no "
            "GDS_PLATFORM_SCOPE declared)",
            trigger.goal, trigger.agents,
        )
    if not candidates:
        return objective_dispatch.unavailable(
            "no open finding to propose from", trigger.goal, trigger.agents
        )

    try:
        raw = asyncio.run(_ask_proposer(measured, [e.host for e in scope], candidates, tenant_id))
    except Exception as exc:  # noqa: BLE001 - a provider outage must not kill the loop
        return objective_dispatch.unavailable(
            f"proposer unavailable: {type(exc).__name__}: {exc}", trigger.goal, trigger.agents
        )

    return objective_dispatch.decide(raw, scope, AGENT_REGISTRY.keys())


# ---------------------------------------------------------------------------
# transport
# ---------------------------------------------------------------------------

def dispatch_mission(goal: str, agents: list, context: dict, key: str) -> dict:
    """Start one mission and wait for its final status."""
    launch = http_json("POST", "/bridge/mission", {
        "goal": goal,
        "agents": list(agents),
        "async": True,
        "context": context,
    }, key)

    mission_id = launch.get("mission_id")
    if not mission_id:
        return {"ok": False, "error": f"launch failed: {launch}"}

    deadline = time.time() + MISSION_TIMEOUT_SECONDS
    result = None
    while time.time() < deadline:
        time.sleep(POLL_INTERVAL_SECONDS)
        result = http_json("GET", f"/bridge/mission/{mission_id}", key=key)
        if isinstance(result, dict) and result.get("status") in ("completed", "failed"):
            break

    if not isinstance(result, dict) or result.get("status") != "completed":
        return {"ok": False, "mission_id": mission_id,
                "error": f"final status: {result.get('status') if isinstance(result, dict) else result}"}

    agents_run = result.get("agent_results") or []
    return {
        "ok": True,
        "mission_id": mission_id,
        "agents": len(agents_run),
        "agents_succeeded": sum(1 for a in agents_run if isinstance(a, dict) and a.get("success")),
        "tool_calls": sum(a.get("tool_calls", 0) for a in agents_run if isinstance(a, dict)),
        "delegations": (result.get("delegation") or {}).get("plan") if isinstance(result.get("delegation"), dict) else None,
        "duration_ms": result.get("duration_ms", 0),
    }


def main() -> int:
    key = get_env("BRIDGE_API_KEY")
    tenant_id = get_env("GDS_TENANT_ID")
    if not key or not tenant_id:
        print("ERROR: BRIDGE_API_KEY and GDS_TENANT_ID must be set in /opt/.env", flush=True)
        return 1

    try:
        import psycopg
        dsn = get_env("DATABASE_URL") or get_env("POSTGRES_DSN")
        conn = psycopg.connect(dsn)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: cannot reach the database: {exc}", flush=True)
        return 1

    try:
        try:
            bind_tenant(conn, tenant_id)
        except Exception as exc:  # noqa: BLE001 - fail closed: no bind, no measurement
            print(f"ERROR: cannot bind tenant {tenant_id} onto the database session: {exc}", flush=True)
            return 1

        measured = collect_measured_state(conn, tenant_id)
        scope, scope_notes = collect_scope(conn, tenant_id)
        candidates = collect_candidates(conn, tenant_id)
    finally:
        conn.close()

    print(f"[{datetime.now(timezone.utc).isoformat()}] measured: {measured}", flush=True)
    for note in scope_notes:
        print(f"  scope: {note}", flush=True)
    print(f"  authorised scope: {len(scope)} target(s) | candidate evidence: {len(candidates)}", flush=True)

    state = load_json(STATE_PATH, {})
    fired = {k: v.get("last_fired_ts", 0) for k, v in state.items()}
    now = time.time()

    triggers = evaluate(measured, DEFAULT_CONDITIONS, fired=fired, now=now)
    if not triggers:
        print("  no condition tripped; nothing started", flush=True)
        return 0

    failures = 0
    audit_gaps = 0
    for trig in triggers:
        print(f"  TRIPPED {trig.condition_id}: {trig.observation}", flush=True)
        # The intent goes on the record BEFORE the action it authorises, in the database and then in the
        # local mirror. A failed audit write is counted and printed, never swallowed.
        tripped_ok = audit_decision(tenant_id, trig, "tripped")
        record_decision(trig, "tripped", audit_recorded=tripped_ok)

        decision = choose_objective(trig, measured, scope, candidates, tenant_id)
        decision_ok = audit_decision(tenant_id, trig, decision.action, decision.as_record())
        record_decision(trig, decision.action, extra=decision.as_record(), audit_recorded=decision_ok)

        if decision.action == objective_dispatch.DISPATCH:
            context = dict(trig.context, trigger=trig.condition_id, objective=decision.objective)
            summary = dispatch_mission(decision.goal, list(decision.agents), context, key)
        elif decision.action == objective_dispatch.FALLBACK:
            print(f"  A2 unavailable ({decision.reason}); running the A1 static goal", flush=True)
            context = dict(trig.context, trigger=trig.condition_id, a2_unavailable=decision.reason)
            summary = dispatch_mission(decision.goal, list(decision.agents), context, key)
        else:
            print(f"  nothing dispatched: {decision.reason}", flush=True)
            summary = {"ok": True, "skipped": decision.reason}

        outcome = "dispatched" if summary.get("ok") else "dispatch_failed"
        result_ok = audit_decision(tenant_id, trig, outcome, {
            "mission_id": summary.get("mission_id"),
            "agents": summary.get("agents"),
            "tool_calls": summary.get("tool_calls"),
            "delegations": summary.get("delegations"),
            "error": summary.get("error"),
            "skipped": summary.get("skipped"),
        })
        record_decision(trig, outcome, audit_recorded=result_ok)
        audit_gaps += sum(1 for ok in (tripped_ok, decision_ok, result_ok) if not ok)

        state.setdefault(trig.condition_id, {})
        state[trig.condition_id]["last_fired_ts"] = int(now)
        state[trig.condition_id]["last_fired_iso"] = datetime.now(timezone.utc).isoformat()
        state[trig.condition_id]["last_observation"] = trig.observation
        state[trig.condition_id]["last_decision"] = decision.action
        state[trig.condition_id]["last_result"] = summary
        save_json(STATE_PATH, state)

        if not summary.get("ok"):
            failures += 1
            print(f"  dispatch FAILED: {summary.get('error')}", flush=True)
        elif summary.get("skipped"):
            print("  recorded as a decision not to act", flush=True)
        else:
            print(f"  dispatched {summary['mission_id']}: {summary['agents']} agents, "
                  f"{summary['tool_calls']} tool calls, {summary['duration_ms']}ms", flush=True)

    if audit_gaps:
        # Not fatal - the work already happened - but a run whose decisions are not in audit_events must
        # be visible to whatever reads the exit status, not only to whoever reads the log.
        print(f"  AUDIT: {audit_gaps} decision record(s) did not reach audit_events", flush=True)

    return 1 if failures or audit_gaps else 0


if __name__ == "__main__":
    sys.exit(main())
