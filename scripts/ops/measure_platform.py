#!/usr/bin/env python3
"""One-command measurement of the GDS OS platform.

Every count in the build sequence was gathered by hand over SSH until this existed. Run it
before and after a phase so a claim about the platform is a measurement, not a memory.

    python3 scripts/ops/measure_platform.py            # human report
    python3 scripts/ops/measure_platform.py --json     # machine report
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

DB = os.environ.get("GDS_DB", "gds_os")
API = os.environ.get("GDS_API", "http://127.0.0.1:8000")
REPO = Path(__file__).resolve().parents[2]

# A database name and a base URL are interpolated into a command line, so neither may carry shell or
# psql metacharacters. This is the control; the nosemgrep markers below are only there to keep the
# release gate from blocking on a value that has already been constrained here.
if not re.fullmatch(r"[A-Za-z0-9_]+", DB):
    raise SystemExit("GDS_DB must be a plain database name (letters, digits, underscore): %r" % DB)
if not re.fullmatch(r"https?://[A-Za-z0-9.:_/-]+", API):
    raise SystemExit("GDS_API must be a plain http(s) base URL: %r" % API)

# The union of what every writer of findings.status records as finished. Authority for the states is
# gds_api/finding_lifecycle.FindingStatus, where rejected, accepted_risk, remediated and closed are
# terminal. 'resolved', 'false_positive' and 'fixed' are not states in that enum, but other producers
# in this repository write them, so they are excluded too. tests/test_measure_autonomy.py asserts this
# list and A1's TERMINAL_STATUSES agree, because two opinions about "still open" is how a headline and
# a trigger start disagreeing about the same estate.
TERMINAL_STATUSES = ("closed", "remediated", "rejected", "accepted_risk",
                     "false_positive", "resolved", "fixed")
TERMINAL_SQL = "('" + "','".join(TERMINAL_STATUSES) + "')"


def psql(sql: str) -> list[list[str]]:
    # nosemgrep -- DB is validated against [A-Za-z0-9_]+ at import, sql is built only in this module
    out = subprocess.run(["sudo", "-u", "postgres", "psql", "-d", DB, "-tAF", "|", "-c", sql], capture_output=True, text=True, cwd="/tmp", timeout=60)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip().splitlines()[-1] if out.stderr.strip() else "psql failed")
    return [line.split("|") for line in out.stdout.strip().splitlines() if line]


def one(sql: str, default: str = "?") -> str:
    rows = psql(sql)
    return rows[0][0] if rows and rows[0] else default


def one_safe(sql: str, default: str = "unknown") -> str:
    """A single value that is allowed to be unreadable.

    Used only for fields whose absence must not take the whole measurement down. A report that dies on
    one column tells the operator nothing; a field that says "unknown" tells them which one.
    """
    try:
        return one(sql)
    except Exception:  # noqa: BLE001 - deliberate: report the gap, do not lose the measurement
        return default


def http(path: str) -> tuple[int, str]:
    # nosemgrep -- API is validated against a plain http(s) URL at import, path is a literal call site
    out = subprocess.run(["curl", "-s", "-m", "8", "-o", "/tmp/.measure_body", "-w", "%{http_code}", f"{API}{path}"], capture_output=True, text=True, timeout=20)
    body = ""
    try:
        body = Path("/tmp/.measure_body").read_text()[:2000]
    except OSError:
        pass
    return int(out.stdout or 0), body


def git(*args: str) -> str:
    out = subprocess.run(["git", *args], capture_output=True, text=True, cwd=REPO, timeout=30)
    return out.stdout.strip()


# ---------------------------------------------------------------------------
# autonomy (A1-A4): is the programme ALIVE, not merely present in the repository
# ---------------------------------------------------------------------------
SELF_INITIATION_STATE = Path(os.environ.get("GDS_SELF_INITIATION_STATE",
                                            "/opt/gds-os/self_initiation_state.json"))
SELF_INITIATION_LOG = Path(os.environ.get("GDS_SELF_INITIATION_LOG",
                                          "/opt/gds-os/self_initiation_decisions.jsonl"))
ADJUSTMENTS_STORE = Path(os.environ.get("GDS_TARGET_ADJUSTMENTS",
                                        "/opt/gds-os/target_adjustments.json"))
CRONTAB = REPO / "config" / "cron" / "root.crontab"

# The callers the autonomy layer depends on. A script that exists in the repository but is in no
# crontab is inert, and that has happened twice: A1 and A4 were both built, tested and never scheduled.
AUTONOMY_JOBS = {
    "A1_self_initiation": "run_self_initiation.py",
    "A4_outcome_learning": "learn_from_engagements.py",
}


def _age_hours(stamp, now: datetime) -> float | None:
    """Hours since an ISO timestamp, or None when there is no usable stamp."""
    if not stamp or not isinstance(stamp, str):
        return None
    try:
        return round((now - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds() / 3600, 1)
    except ValueError:
        return None


def _scheduled(crontab_path: Path) -> dict:
    """Is each autonomy caller in a live crontab line? None means the file could not be read."""
    try:
        lines = [line for line in crontab_path.read_text().splitlines()
                 if line.strip() and not line.strip().startswith("#")]
    except OSError:
        return {name: None for name in AUTONOMY_JOBS}
    return {name: any(script in line for line in lines) for name, script in AUTONOMY_JOBS.items()}


def autonomy_report(state_path: Path = SELF_INITIATION_STATE, log_path: Path = SELF_INITIATION_LOG,
                    store_path: Path = ADJUSTMENTS_STORE, crontab_path: Path = CRONTAB) -> dict:
    """What the autonomy layer has actually done, from the files it leaves behind.

    Absent files are reported as absent, never as zero. "No condition has ever fired" and "the runner
    has never run" are different statements, and this layer's whole history is of the second being
    mistaken for the first.
    """
    now = datetime.now(timezone.utc)

    conditions = []
    state_present = state_path.is_file()
    if state_present:
        try:
            state = json.loads(state_path.read_text())
        except ValueError:
            state = {}
        for condition_id, entry in sorted(state.items()) if isinstance(state, dict) else []:
            if not isinstance(entry, dict):
                continue
            last = entry.get("last_result") or {}
            conditions.append({
                "condition": condition_id,
                "last_fired": entry.get("last_fired_iso") or "unknown",
                "hours_ago": _age_hours(entry.get("last_fired_iso"), now),
                "decision": entry.get("last_decision") or "unknown",
                "observation": entry.get("last_observation"),
                "mission_id": last.get("mission_id"),
                "agents": last.get("agents"),
                "tool_calls": last.get("tool_calls"),
                "delegations": last.get("delegations"),
            })

    log_lines = None
    last_log = None
    unrecorded = None
    preaudit = None
    if log_path.is_file():
        lines = log_path.read_text(errors="replace").splitlines()
        log_lines = len(lines)
        last_log = lines[-1][:200] if lines else None
        # A1 writes each decision to audit_events as well as to this file. A line saying it did not is a
        # gap in the platform's own record of acting without a human, so it is counted rather than
        # assumed away. Lines written before the audit trail existed carry no flag at all, and are
        # counted separately: "not recorded" and "not yet auditable" are different admissions.
        unrecorded = 0
        preaudit = 0
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            flag = entry.get("audit_recorded")
            if flag is False:
                unrecorded += 1
            elif flag is None:
                preaudit += 1

    store = {"present": store_path.is_file(), "targets": None, "newest_learned": None,
             "hours_ago": None, "basis": None}
    if store["present"]:
        try:
            data = json.loads(store_path.read_text())
        except ValueError:
            data = {}
        entries = {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
        store["targets"] = len(entries)
        stamps = [v.get("learned_at") for v in entries.values() if v.get("learned_at")]
        if stamps:
            newest = max(stamps)
            store["newest_learned"] = newest
            store["hours_ago"] = _age_hours(newest, now)
            store["basis"] = next((v.get("basis") for v in entries.values()
                                   if v.get("learned_at") == newest), None)

    return {
        "scheduled": _scheduled(crontab_path),
        "self_initiation": {
            "state_present": state_present,
            "conditions": conditions,
            "decision_log_lines": log_lines,
            "decisions_unrecorded": unrecorded,
            "decisions_preaudit": preaudit,
            "last_log": last_log,
        },
        "learning": store,
    }


def measure() -> dict:
    code, version_body = http("/health/version")
    try:
        version = json.loads(version_body)
    except ValueError:
        version = {}

    # TWO STORES, TWO SEVERITY TABLES. This used to compute one breakdown over security_findings and
    # print it beside an open count that combined BOTH stores, so the numbers under the headline did
    # not describe the set the headline named. Measured 30 Nov 2026: 314 container findings (9 critical,
    # 129 high) in the uuid store were invisible in this table.
    sev_live = {row[0]: int(row[1]) for row in psql(
        f"select severity, count(*) from findings where status not in {TERMINAL_SQL} "
        "group by 1 order by 2 desc"
    )}
    sev_legacy = {row[0]: int(row[1]) for row in psql(
        "select severity, count(*) from security_findings where status='open' group by 1 order by 2 desc"
    )}

    tenant_tables = int(one(
        "select count(*) from information_schema.columns where table_schema='public' "
        "and column_name='tenant_id' and table_name in "
        "(select table_name from information_schema.tables where table_schema='public' and table_type='BASE TABLE')"
    ) or 0)
    forced = int(one(
        "select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace "
        "join information_schema.columns col on col.table_name=c.relname and col.column_name='tenant_id' "
        "and col.table_schema='public' where n.nspname='public' and c.relkind='r' and c.relforcerowsecurity"
    ) or 0)
    unforced = [r[0] for r in psql(
        "select c.relname from pg_class c join pg_namespace n on n.oid=c.relnamespace "
        "join information_schema.columns col on col.table_name=c.relname and col.column_name='tenant_id' "
        "and col.table_schema='public' where n.nspname='public' and c.relkind='r' and not c.relforcerowsecurity order by 1"
    )]

    # The dumps live in daily/; the top level also holds unrelated artifacts, so a top-level
    # scan reported a 128h-old file while a real 8h-old dump sat one directory down.
    backup_root = Path("/var/backups/gds")
    dumps = sorted(backup_root.rglob("*.dump")) if backup_root.is_dir() else []
    newest_dump = dumps[-1].name if dumps else "none"
    dump_age_h = "?"
    if dumps:
        age = datetime.now(timezone.utc).timestamp() - dumps[-1].stat().st_mtime
        dump_age_h = f"{age / 3600:.1f}"

    log = Path("/var/log/gds-backup.log")
    offhost = "unknown"
    if log.is_file():
        for line in reversed(log.read_text(errors="replace").splitlines()[-40:]):
            # The newest marker decides, not any marker: an older "not configured" line in the same log
            # tail made this report "not configured" while B2 uploads were succeeding every night.
            if "OFFHOST_B2 ok" in line:
                offhost = "verified off-host (B2)"
                break
            if "OFFHOST OK" in line or "offhost copy ok" in line.lower():
                offhost = "copying"
                break
            if "OFFHOST_NOT_CONFIGURED" in line:
                offhost = "not configured"
                break

    # Cloud posture writes to the uuid-keyed findings table with status 'observed', so a register that
    # counts only security_findings status='open' reports a clean cloud domain while holding real
    # misconfigurations. Counted here so the headline can never quietly exclude them again.
    cloud = "unknown"
    try:
        cspm = subprocess.run(
            ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAc",
             "SELECT count(*) FROM findings WHERE source = 'cspm' AND status = 'observed'"],
            capture_output=True, text=True, timeout=30).stdout.strip()
        last_eval = subprocess.run(
            ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAc",
             "SELECT COALESCE(to_char(max(created_at),'YYYY-MM-DD HH24:MI'),'never') "
             "FROM cloud_posture_evaluation_runs"],
            capture_output=True, text=True, timeout=30).stdout.strip()
        cloud = f"cspm findings={cspm}, last posture evaluation={last_eval}"
    except Exception as exc:
        cloud = f"unreadable ({type(exc).__name__})"

    # TWO FINDING STORES, and reporting one understated the estate. security_findings is integer-keyed
    # and written by the scanners; `findings` is uuid-keyed and written by cloud posture and the
    # container scanner. Cloud misconfigurations live in the second. "Open" here is NOT status='open':
    # `findings` follows EDP-007's fifteen-state lifecycle and begins at 'observed', so open means not
    # terminal. Measured 30 Nov 2026: 314 container findings (9 critical, 129 high) that the headline
    # never counted.
    # THE NAMES HERE WERE THE OTHER WAY ROUND. This pair - total and open for the uuid-keyed store -
    # was called "legacy", and the report printed it on a line labelled "legacy", while the headline
    # line labelled "findings" was reading security_findings. The live register was being reported as
    # the legacy one and the legacy one as the register. They are now named for the table they read.
    live_total = live_open = 0
    try:
        out = subprocess.run(
            ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAc",
             "SELECT count(*) || '|' || count(*) FILTER (WHERE status NOT IN "
             f"{TERMINAL_SQL}) FROM findings"],
            capture_output=True, text=True, timeout=30).stdout.strip()
        if "|" in out:
            live_total, live_open = (int(x) for x in out.split("|", 1))
    except Exception:
        pass

    # One number the headline can quote that cannot omit either store.
    all_open = live_open
    try:
        tot = subprocess.run(
            ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAc",
             "SELECT (SELECT count(*) FROM security_findings WHERE status='open')"
             f" + (SELECT count(*) FROM findings WHERE status NOT IN {TERMINAL_SQL})"],
            capture_output=True, text=True, timeout=30).stdout.strip()
        if tot:
            all_open = int(tot)
    except Exception:
        pass

    # An upload that succeeded proves the object left the host. It does NOT prove the object can be
    # turned back into a database, and that is the only thing that matters after a total host loss.
    # The rehearsal record is the authority when it exists; the upload marker is only a fallback.
    drill = Path("/var/lib/gds-offhost-drill.json")
    offhost_restore = "never rehearsed"
    if drill.is_file():
        try:
            rec = json.loads(drill.read_text())
            age_d = (datetime.now(timezone.utc) - datetime.fromisoformat(rec["at"])).days
            offhost_restore = "%s %dd ago, %s tables" % (
                "verified" if rec.get("ok") else "FAILED", age_d, rec.get("tables_checked", "?"))
        except Exception:
            offhost_restore = "record unreadable"

    return {
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "release": {
            "sha": version.get("sha", git("rev-parse", "HEAD")[:40]),
            "branch": version.get("branch", git("rev-parse", "--abbrev-ref", "HEAD")),
            "tree_clean": version.get("tree_clean", git("status", "--porcelain") == ""),
            "schema_version": version.get("schema_version"),
            "health_http": code,
        },
        "database": {
            "tables": int(one("select count(*) from information_schema.tables where table_schema='public'") or 0),
            "migrations_recorded": int(one("select count(*) from schema_migrations") or 0),
            "tenant_tables": tenant_tables,
            "tenant_tables_forced": forced,
            "tenant_tables_unforced": unforced,
        },
        # THE LIVE REGISTER. `findings` is uuid-keyed and every current writer lands here: cloud
        # posture ('observed'), the container scanner, the deterministic estate scan and the pentest
        # tools. Open is not status='open' - the lifecycle begins at 'observed' - so it means not
        # terminal.
        "findings": {
            "store": "findings",
            "total": live_total,
            "open": live_open,
            "open_by_severity": sev_live,
            # created_at is what this table's own readers order by (run_self_initiation, the
            # candidates query), but the column is not in a repository migration, so a wrong guess
            # here must degrade to "unknown" rather than fail the whole report.
            "newest": one_safe("select max(created_at)::date from findings"),
        },
        # THE INTEGER-KEYED STORE. Still written by some scanners and still what the SLO objectives
        # read. Kept separate on purpose: the two stores hold different findings, so one severity
        # table over both would describe neither.
        "scanner_findings": {
            "store": "security_findings",
            "total": int(one("select count(*) from security_findings") or 0),
            "open": int(one("select count(*) from security_findings where status='open'") or 0),
            "open_by_severity": sev_legacy,
            "newest": one_safe("select max(detected_at)::date from security_findings"),
        },
        "all_open": all_open,
        "backups": {
            "dumps_present": len(dumps),
            "newest": newest_dump,
            "newest_age_hours": dump_age_h,
            "archive_mode": one("show archive_mode"),
            "offhost": offhost,
            "offhost_restore": offhost_restore,
            "cloud": cloud,
        },
        "autonomy": autonomy_report(),
        "disk_root_used_pct": subprocess.run(
            ["df", "-h", "/"], capture_output=True, text=True
        ).stdout.strip().splitlines()[-1].split()[4] if True else "?",
    }


def _autonomy_line(a: dict) -> str:
    """One line, because the point is whether A1 and A4 have ever done anything on this host."""
    jobs = ", ".join(f"{name} {'scheduled' if on else 'NOT SCHEDULED' if on is False else 'unknown'}"
                     for name, on in a["scheduled"].items())
    si = a["self_initiation"]
    if not si["state_present"]:
        fired = "A1 has never run (no state file)"
    elif not si["conditions"]:
        fired = "A1 has run and no condition has ever fired"
    else:
        parts = []
        for row in si["conditions"]:
            age = f"{row['hours_ago']}h ago" if row["hours_ago"] is not None else "at an unknown time"
            detail = [row["decision"]]
            if row["mission_id"]:
                detail.append(f"{row['mission_id']}")
            if row["agents"] is not None:
                detail.append(f"{row['agents']} agents, {row['tool_calls']} tool calls")
            detail.append("delegated" if row["delegations"] else "no delegation")
            parts.append(f"{row['condition']} {age}: " + ", ".join(detail))
        fired = "A1 " + "; ".join(parts)
    if si.get("decisions_unrecorded"):
        fired += f"; {si['decisions_unrecorded']} decision(s) NOT in audit_events"
    if si.get("decisions_preaudit"):
        fired += f"; {si['decisions_preaudit']} decision(s) predate the audit trail"
    learn = a["learning"]
    if not learn["present"]:
        learned = "A4 store absent"
    elif not learn["targets"]:
        learned = "A4 store empty"
    else:
        learned = (f"A4 {learn['targets']} target(s), newest {learn['hours_ago']}h ago"
                   if learn["hours_ago"] is not None
                   else f"A4 {learn['targets']} target(s), no timestamp")
    return f"{jobs}; {fired}; {learned}"


def report(m: dict) -> str:
    r, d, f, b = m["release"], m["database"], m["findings"], m["backups"]
    s = m["scanner_findings"]
    sev = ", ".join(f"{k} {v}" for k, v in f["open_by_severity"].items()) or "none open"
    sev_old = ", ".join(f"{k} {v}" for k, v in s["open_by_severity"].items()) or "none open"
    unforced = ", ".join(d["tenant_tables_unforced"]) or "none"
    return "\n".join([
        f"GDS OS measured {m['measured_at']}",
        "",
        f"  release      {r['sha'][:12]} on {r['branch']}, tree_clean={r['tree_clean']}, "
        f"schema {r['schema_version']}, health {r['health_http']}",
        f"  database     {d['tables']} tables, {d['migrations_recorded']} migrations recorded",
        f"  isolation    {d['tenant_tables_forced']}/{d['tenant_tables']} tenant tables forced; unforced: {unforced}",
        f"  findings     {f['open']} open of {f['total']} in the live register (findings), "
        f"newest {f['newest']}",
        f"               {sev}",
        f"  backups      {b['dumps_present']} dumps, newest {b['newest']} ({b['newest_age_hours']}h old), "
        f"archive_mode={b['archive_mode']}, off-host={b['offhost']}, off-host restore={b['offhost_restore']}",
        f"  cloud        {b['cloud']}",
        f"  scanners     {s['open']} open of {s['total']} in the integer-keyed store "
        f"(security_findings), newest {s['newest']}",
        f"               {sev_old}",
        f"  estate       {m['all_open']} open findings across both stores",
        f"  autonomy     {_autonomy_line(m['autonomy'])}",
        f"  disk         root {m['disk_root_used_pct']} used",
    ])


if __name__ == "__main__":
    result = measure()
    print(json.dumps(result, indent=2) if "--json" in sys.argv else report(result))
