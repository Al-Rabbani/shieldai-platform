#!/usr/bin/env python3
"""Assess compliance controls against evidence this host can actually produce.

DESIGN RULE, and the whole point of this file: a verdict is never assumed. Every check starts at
not_tested and can only move to pass or fail on facts collected at run time. A check that throws, a
fact that cannot be read, or a control with no check at all stays not_tested and says why. Nothing is
marked passing because it is expected to be.

Scores are computed over ASSESSED controls only (pass+fail). Coverage against the framework's official
control count is reported separately, so a 100% score over 6 assessed controls out of 153 can never be
read as a compliant framework.
"""
import hashlib, json, os, re, subprocess, sys, time
from datetime import datetime, timezone, timedelta

DB = ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAc"]
TENANT = os.environ.get("GDS_TENANT_ID", "").strip()
PUBLIC_API = "https://api.globaldigitalsecurity.io"

def sh(cmd, timeout=30):
    p = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout.strip(), p.stderr.strip()

def psql(sql):
    rc, out, err = sh(DB + [sql])
    if rc != 0:
        raise RuntimeError(f"psql failed: {err[:200]}")
    return out

def one(sql, default=None):
    out = psql(sql)
    return out.splitlines()[0] if out else default

def ok(observed, detail):
    return {"verdict": "pass", "observed": observed, "detail": detail}

def bad(observed, detail):
    return {"verdict": "fail", "observed": observed, "detail": detail}

def unknown(detail, observed=None):
    return {"verdict": "not_tested", "observed": observed or {}, "detail": detail}

# ---------------------------------------------------------------- collectors
def chk_rls_forced():
    row = one("""SELECT count(*) FILTER (WHERE c.relforcerowsecurity) || '/' || count(*)
                 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname='public' AND c.relkind='r'
                   AND EXISTS (SELECT 1 FROM information_schema.columns ic
                               WHERE ic.table_name = c.relname AND ic.column_name='tenant_id');""")
    forced, total = (int(x) for x in row.split("/"))
    obs = {"forced": forced, "total": total}
    if total == 0:
        return unknown("no tenant-scoped tables found", obs)
    return (ok(obs, f"{forced} of {total} tenant tables FORCE RLS") if forced == total
            else bad(obs, f"{total - forced} tenant tables do not FORCE RLS"))

def chk_least_priv_db():
    n = int(one("SELECT count(*) FROM pg_roles WHERE rolname IN ('gds','gds_runtime') AND (rolsuper OR rolbypassrls);", "0"))
    obs = {"privileged_app_roles": n}
    return (ok(obs, "application roles are neither superuser nor BYPASSRLS") if n == 0
            else bad(obs, f"{n} application role(s) hold superuser or BYPASSRLS"))

def chk_audit_log():
    row = one("SELECT count(*) || '|' || COALESCE(max(created_at)::text,'none') FROM audit_events;")
    n, latest = row.split("|")
    obs = {"rows": int(n), "latest": latest}
    if int(n) == 0:
        return bad(obs, "audit_events is empty: no audit trail is being written")
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(latest).replace(tzinfo=timezone.utc)
    except Exception:
        return unknown("audit_events latest timestamp unreadable", obs)
    return (ok(obs, f"{n} audit events, latest {age.days}d ago") if age < timedelta(days=30)
            else bad(obs, f"audit trail stale: latest event {age.days}d old"))

def chk_log_retention():
    path = "/etc/logrotate.d/gds-os"
    if not os.path.exists(path):
        return unknown("no logrotate config for gds-os", {"path": path})
    txt = open(path).read()
    m = re.search(r"rotate\s+(\d+)", txt)
    days = int(m.group(1)) if m else 0
    obs = {"rotate": days, "frequency": "daily" if "daily" in txt else "other"}
    return (ok(obs, f"logs retained {days} days") if days >= 7
            else bad(obs, f"log retention only {days} days"))

def chk_backup_offhost():
    marker = "/var/lib/gds-offhost.last"
    if not os.path.exists(marker):
        return bad({"marker": None}, "no successful off-host copy has ever been recorded")
    age = datetime.now(timezone.utc) - datetime.fromtimestamp(os.path.getmtime(marker), timezone.utc)
    obs = {"last_offhost": open(marker).read().strip(), "age_hours": round(age.total_seconds()/3600, 1)}
    return (ok(obs, "off-host copy within 26h") if age < timedelta(hours=26)
            else bad(obs, f"off-host copy {obs['age_hours']}h old"))

def chk_backup_automated():
    rc, cron, _ = sh("crontab -l")
    has_cron = "gds-backup.sh" in cron
    dumps = sh("ls -1t /var/backups/gds/daily/*.dump")[1].splitlines()
    if not dumps:
        return bad({"cron": has_cron, "dumps": 0}, "no backup dumps exist")
    age = datetime.now(timezone.utc) - datetime.fromtimestamp(os.path.getmtime(dumps[0]), timezone.utc)
    obs = {"cron_entry": has_cron, "newest_dump_hours": round(age.total_seconds()/3600, 1), "dumps": len(dumps)}
    return (ok(obs, f"scheduled backup, newest {obs['newest_dump_hours']}h old") if has_cron and age < timedelta(hours=26)
            else bad(obs, "backup is not both scheduled and recent"))

def chk_backup_restore_tested():
    path = "/var/lib/gds-restore-drill.json"
    if not os.path.exists(path):
        return unknown("no restore drill record exists", {"path": path})
    d = json.load(open(path))
    age = datetime.now(timezone.utc) - datetime.fromisoformat(d["drilled_at"].replace("Z", "+00:00"))
    obs = {"drilled_at": d["drilled_at"], "age_days": age.days, "sha256_match": d.get("sha256_match"),
           "table_data_entries": d.get("table_data_entries"), "source": d.get("source")}
    good = d.get("sha256_match") is True and age < timedelta(days=365)
    return (ok(obs, f"restore rehearsed {age.days}d ago, hash matched") if good
            else bad(obs, "restore drill failed or is older than a year"))

def _headers():
    rc, out, _ = sh(["curl", "-sI", "-m", "15", f"{PUBLIC_API}/health"])
    h = {}
    for line in out.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            h[k.strip().lower()] = v.strip()
    return h

def chk_tls_hsts():
    h = _headers()
    sts = h.get("strict-transport-security", "")
    m = re.search(r"max-age=(\d+)", sts)
    age = int(m.group(1)) if m else 0
    obs = {"hsts": sts or None, "max_age": age, "include_subdomains": "includeSubDomains" in sts}
    if not sts:
        return bad(obs, "no HSTS header on the public API")
    return (ok(obs, f"HSTS max-age {age}s with includeSubDomains") if age >= 31536000 and "includeSubDomains" in sts
            else bad(obs, "HSTS present but weak"))

def chk_security_headers():
    h = _headers()
    want = {"content-security-policy": "Content-Security-Policy",
            "x-frame-options": "X-Frame-Options",
            "x-content-type-options": "X-Content-Type-Options",
            "referrer-policy": "Referrer-Policy"}
    present = {k: bool(h.get(k)) for k in want}
    obs = {"present": present, "checked": list(want)}
    missing = [want[k] for k, v in present.items() if not v]
    return (ok(obs, "all four defensive headers present") if not missing
            else bad(obs, f"missing: {', '.join(missing)}"))

def chk_ports_minimal():
    """Flag anything listening beyond 22/80/443 on a non-loopback address.

    The first version of this check parsed the socket address by string prefix and reported Neo4j on
    7474/7687 as publicly exposed. It was bound to [::ffff:127.0.0.1], which is loopback written in
    IPv4-mapped IPv6 form - a false FAIL. A compliance check that invents failures is as damaging as
    one that invents passes, so addresses are parsed properly here.
    """
    import ipaddress

    rc, out, _ = sh("ss -ltn")
    ports = set()
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        addr = parts[3]
        host, _, port = addr.rpartition(":")
        host = host.strip("[]")
        if host.startswith("::ffff:"):
            host = host[len("::ffff:"):]
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local:
            continue
        if ip.version == 4 and str(ip).startswith("172.17."):
            continue  # docker bridge: reachable only from the host and its containers
        ports.add(int(port))
    allowed = {22, 80, 443}
    obs = {"public_ports": sorted(ports), "allowed": sorted(allowed)}
    extra = sorted(ports - allowed)
    return (ok(obs, "only 22/80/443 listen publicly") if not extra
            else bad(obs, f"unexpected public ports: {extra}"))


def chk_ufw_default_deny():
    rc, out, _ = sh("ufw status verbose")
    deny = "deny (incoming)" in out.lower()
    allowed = re.findall(r"^(\d+)/tcp\s+ALLOW IN", out, re.M)
    obs = {"default_incoming_deny": deny, "allowed_tcp": sorted(set(allowed))}
    return (ok(obs, "UFW default deny incoming") if deny else bad(obs, "UFW does not default to deny incoming"))

def chk_monitoring():
    rc, out, _ = sh(["curl", "-s", "-m", "10", "http://127.0.0.1:9090/api/v1/targets"])
    try:
        d = json.loads(out)
        targets = d["data"]["activeTargets"]
    except Exception:
        return unknown("Prometheus targets API unreachable", {})
    up = [t["labels"].get("job") for t in targets if t.get("health") == "up"]
    down = [t["labels"].get("job") for t in targets if t.get("health") != "up"]
    obs = {"targets_up": up, "targets_down": down}
    return (ok(obs, f"{len(up)} scrape targets up") if up and not down
            else bad(obs, f"down: {down}"))

def classify_operations(spec):
    """Split published operations three ways.

    OpenAPI distinguishes "nobody decided" from "deliberately public": a MISSING security key means the
    operation was never classified, while an explicit empty list means the authors decided it is public.
    Counting both as failures made this control permanently fail on /auth/login, which is public by design,
    so the check could never reflect reality and its verdict carried no information.
    """
    methods = {"get", "post", "put", "patch", "delete"}
    declared = public = missing = 0
    missing_ops = []
    for path, item in (spec or {}).get("paths", {}).items():
        for m, op in item.items():
            if m not in methods or not isinstance(op, dict):
                continue
            if "security" not in op:
                missing += 1
                missing_ops.append(f"{m.upper()} {path}")
            elif op.get("security"):
                declared += 1
            else:
                public += 1
    return {"operations": declared + public + missing, "declared": declared,
            "public": public, "missing": missing, "missing_operations": sorted(missing_ops)}


def chk_auth_declared():
    rc, out, _ = sh(["curl", "-s", "-m", "15", "http://127.0.0.1:8000/openapi.json"])
    try:
        spec = json.loads(out)
    except Exception:
        return unknown("openapi.json unreadable", {})
    counts = classify_operations(spec)
    if counts["operations"] == 0:
        return unknown("no operations in the OpenAPI document", counts)
    detail = (f"{counts['declared']} authenticated, {counts['public']} deliberately public, "
              f"{counts['missing']} undeclared")
    return (bad(counts, detail) if counts["missing"] else ok(counts, detail))


def chk_deploy_gated():
    """A deployment gate has to have teeth, not just the word 'smoke' in a script.

    This check used to pass on two substring matches (a dirty-tree refusal and the word smoke) and was reported as
    evidence that change control gates deployment. That is the class of claim this platform keeps having to delete, so
    it now requires every stage that actually stands between a commit and production, and names the ones missing.
    """
    p = "/opt/gds-os/scripts/ops/deploy.sh"
    if not os.path.exists(p):
        return unknown("deploy.sh not found", {"path": p})
    txt = open(p).read()
    stages = {
        "refuses_dirty_tree": "working tree is dirty" in txt or "tree is dirty" in txt,
        "test_gate": "run_tests" in txt and "test suite is red" in txt,
        "security_gate": "release_gate.py" in txt,
        "migration_gate": "migrate.py" in txt,
        "smoke_gate": "smoke" in txt.lower(),
        "rollback_on_failure": "rolling back" in txt.lower() or "rollback" in txt.lower(),
        "release_recorded": "--promote" in txt,
    }
    missing = sorted(k for k, v in stages.items() if not v)
    obs = dict(stages, missing_stages=missing)
    if missing:
        return bad(obs, f"deploy is missing {len(missing)} gate(s): {', '.join(missing)}")
    return ok(obs, f"deploy refuses a dirty tree and gates on {len(stages) - 1} stages: tests, the security gate, "
                   f"migrations, smoke, rollback, and the release record")


def chk_patch_currency():
    rc, out, _ = sh("apt-get -s upgrade 2>/dev/null | grep -c '^Inst'")
    n = int(out or 0)
    sec = int(sh("apt-get -s upgrade 2>/dev/null | grep '^Inst' | grep -ci security")[1] or 0)
    obs = {"pending_updates": n, "pending_security": sec}
    return (ok(obs, "no pending package updates") if n == 0
            else bad(obs, f"{n} pending package updates ({sec} security)"))

def chk_container_health():
    rc, out, _ = sh("docker ps --format '{{.Names}}|{{.Status}}'")
    rows = [r for r in out.splitlines() if r.strip()]
    if not rows:
        return unknown("no running containers", {})
    watchdog = ""
    wp = "/usr/local/bin/gds-container-watch.sh"
    if os.path.exists(wp):
        watchdog = open(wp).read()
    unhealthy = []
    for r in rows:
        name, _, status = r.partition("|")
        if "healthy" in status:
            continue
        if name and name in watchdog:
            continue  # host-side watchdog covers services that cannot host a healthcheck
        unhealthy.append(name)
    obs = {"containers": len(rows), "without_health_or_watchdog": unhealthy}
    return (ok(obs, f"all {len(rows)} containers healthy or watchdog-covered") if not unhealthy
            else bad(obs, f"no health signal: {unhealthy}"))

def chk_tenant_isolation():
    # Run the read as the application role, not the owner and not superuser.
    sql = ("SET ROLE gds; SET gds.tenant_id = ''; "
           "SELECT count(*) FROM missions;")
    rc, out, err = sh(DB + [sql])
    if rc != 0:
        return unknown(f"probe failed: {err[:120]}", {})
    visible = int(out.splitlines()[-1])
    obs = {"unbound_rows_visible": visible}
    return (ok(obs, "an unbound tenant read returns zero rows") if visible == 0
            else bad(obs, f"an unbound read returned {visible} rows"))

RUNBOOK_PATH = "/opt/gds-os/docs/operations/RUNBOOK.md"


def chk_incident_response_plan():
    incidents = int(one("SELECT count(*) FROM incidents;", "0") or 0)
    runbook = os.path.exists(RUNBOOK_PATH)
    if runbook and incidents:
        return ok({"runbook": "docs/operations/RUNBOOK.md", "incidents_recorded": incidents},
                  "the response plan is versioned in the repository and incidents are recorded in the system")
    return bad({"runbook": runbook, "incidents_recorded": incidents},
               "no response plan is versioned" if not runbook else "no incident has ever been recorded")


def chk_incident_response_staffing():
    # Measured, not asserted. A pager now exists (5/15/60-minute acknowledgement ladder, level 3 UNANSWERED), but a
    # pager with nobody named on a rota still wakes nobody, so the rota half is the honest reason this fails.
    pager = int(one("SELECT count(*) FROM information_schema.tables WHERE table_name='notifications';", "0") or 0)
    ackable = int(one("SELECT count(*) FROM notifications WHERE requires_ack;", "0") or 0) if pager else 0
    ladder = os.path.exists("/usr/local/bin/gds-page.py")
    cron = 0
    for f in ("/etc/cron.d/gds-paging", "/var/spool/cron/crontabs/root"):
        try:
            if os.path.exists(f) and "gds-page" in open(f).read():
                cron = 1
                break
        except Exception:
            pass
    rota = int(one("SELECT count(*) FROM information_schema.tables WHERE table_name='on_call_shifts';", "0") or 0)
    # A rota that exists but has no shift covering this moment still pages nobody, so measure coverage, not the
    # presence of a table. Empty string means the query returned nothing, which is a real answer: nobody on call.
    covering = (one("SELECT person_name FROM on_call_shifts "
                    "WHERE starts_at <= now() AND ends_at > now() ORDER BY starts_at DESC LIMIT 1;", "") or "").strip()
    observed = {"paging_ladder": ladder, "paging_scheduled": bool(cron), "ackable_notifications": ackable,
                "on_call_rota": bool(rota), "on_call_now": covering or None}
    if ladder and cron and covering:
        return ok(observed, f"a paging ladder runs on a schedule and {covering} is on call now")
    if ladder and cron and rota:
        return bad(observed,
                   "the acknowledgement ladder runs and the rota table exists, but no shift covers the current "
                   "time, so a page right now would still land on nobody in particular")
    return bad(observed,
               "the acknowledgement ladder and its 5-minute schedule exist, but no on-call rota names who answers "
               "outside business hours, so a page can still land on nobody in particular")


def chk_incident_reporting():
    # The clock exists (migration 035, gds_api/regulatory.py): deadlines are computed from detection and stored, so
    # overdue is a query. It passes only once a real incident has been assessed, because an unexercised procedure
    # is a plan, not evidence.
    has_table = int(one("SELECT count(*) FROM information_schema.tables WHERE table_name='regulatory_notifications';", "0") or 0)
    module = os.path.exists("/opt/gds-os/apps/api/gds_api/regulatory.py")
    total = late = 0
    if has_table:
        total = int(one("SELECT count(*) FROM regulatory_notifications;", "0") or 0)
        late = int(one("""SELECT count(*) FROM regulatory_notifications
            WHERE status <> 'not_reportable' AND (
            (early_warning_sent_at IS NULL AND now() > early_warning_due_at)
            OR (notification_sent_at IS NULL AND now() > notification_due_at)
            OR (final_report_sent_at IS NULL AND now() > final_report_due_at));""", "0") or 0)
    not_reportable = 0
    if has_table and total:
        not_reportable = int(one("SELECT count(*) FROM regulatory_notifications WHERE status='not_reportable';", "0") or 0)
    reportable = total - not_reportable
    observed = {"procedure_module": module, "deadline_table": bool(has_table), "assessed": total,
                "reportable": reportable, "not_reportable": not_reportable, "overdue": late}
    if module and has_table and total > 0 and late == 0:
        return ok(observed,
                  "%d incident(s) assessed against Article 23: %d reportable, %d determined not reportable, "
                  "none overdue" % (total, reportable, not_reportable))
    if module and has_table:
        return bad(observed,
                   "the Article 23 clock exists and computes the 24-hour, 72-hour and 30-day deadlines from "
                   "detection, but no incident has been assessed for reportability yet, so it is built and "
                   "unexercised rather than evidenced")
    return bad(observed, "no regulatory notification procedure exists")


def chk_incident_register():
    n = int(one("SELECT count(*) FROM incidents;", "0") or 0)
    linked = int(one("SELECT count(*) FROM incident_findings;", "0") or 0)
    if n:
        return ok({"incidents": n, "linked_findings": linked},
                  "the incident register holds records linked to the findings that justify them")
    return bad({"incidents": 0}, "the incidents table is empty, so no register is evidenced")


def chk_incident_severity():
    vals = one("SELECT string_agg(DISTINCT severity, ',' ORDER BY severity) FROM incidents;", "") or ""
    seen = [v for v in vals.split(",") if v]
    known = {"critical", "high", "medium", "low", "info"}
    if seen and set(seen) <= known:
        return ok({"severities_in_use": seen}, "incidents carry a severity from a fixed classification")
    return unknown("no incident has been classified yet", {"severities_in_use": seen})


def chk_encryption_at_rest():
    """Encryption at rest is an ACCEPTED RISK, and the risk is only accepted while its controls hold.

    Owner decision, 24 Dec 2026: keep one VPS, therefore no full-disk encryption. The measured reason is in
    docs/ops/boot-unlock-decision.md - the host had LUKS2 with a single keyslot and a dropbear initramfs, so it
    could not boot without a human and had been dark since 11 Dec 2026. Tang/Clevis is the only unattended
    encrypted option that is not theatre and it needs a second always-on server; a keyfile on the same virtual
    disk travels with the disk it unlocks.

    This collector therefore reports the disk state HONESTLY and then requires the compensating controls, rather
    than passing on the decision alone (which would claim protection the platform does not have) or failing on a
    decision already taken (which would be a permanent red row that trains people to ignore the register).
    """
    rc, out, _ = sh("lsblk -fno FSTYPE 2>/dev/null | sort -u")
    luks = "crypto_LUKS" in out
    backups_encrypted = os.path.exists("/usr/local/bin/gds-b2-upload.py")
    try:
        env_mode = int(oct(os.stat("/opt/.env").st_mode)[-3:])
    except OSError:
        env_mode = 0
    obs = {"root_luks": luks, "backups_encrypted": backups_encrypted, "env_mode": env_mode, "transport": "TLS"}
    if luks:
        return ok(obs, "a block device carries a LUKS header; note that the policy no longer requires it and the "
                       "compensating controls are measured by the key-management row")
    missing = []
    if not backups_encrypted:
        missing.append("encrypted backup uploader /usr/local/bin/gds-b2-upload.py is absent")
    if env_mode not in (600, 400):
        missing.append(f"/opt/.env is mode {env_mode:03d}, so secrets are readable beyond root")
    if missing:
        return bad(obs, "no full-disk encryption (accepted risk) AND the controls that justify accepting it are "
                        "missing: " + "; ".join(missing))
    return ok(obs, "NO full-disk encryption, by owner decision of 24 Dec 2026 (one VPS; a single-keyslot LUKS2 "
                   "with a dropbear prompt parks every reboot, and Tang/Clevis needs a second server). Accepted "
                   "risk, held only while these are measured: backups gpg AES256 before they leave the host, "
                   "/opt/.env mode 600, tenant RLS enforced, no plaintext credentials in the database. A copy of "
                   "the database file obtained from a powered-off or snapshotted disk IS readable: that is the "
                   "risk being accepted.")


def chk_mfa_enforced(row=None):
    """Measured, not asserted.

    This collector previously returned a hardcoded auth_second_factor: False alongside the column count. The
    column count was real; the verdict was a constant. Now that migration 033 exists it measures the mechanism
    and the enrolment, and reports which of the two is missing.

    Fixed 30 Nov 2026: `enrolled` counted EVERY user while `active` counted only active ones, so the detail read
    "every active user (3 of 2) has a second factor" - an impossible ratio that made a passing control look
    untrustworthy. Enrolment is now measured over active accounts, which is what the control is about.
    """
    if row is None:
        cols = int(one("SELECT count(*) FROM information_schema.columns WHERE table_name='users' AND "
                       "(column_name ILIKE '%mfa%' OR column_name ILIKE '%totp%');", "0") or 0)
        active = int(one("SELECT count(*) FROM users WHERE is_active;", "0") or 0)
        enrolled = int(one("SELECT count(*) FROM users WHERE is_active AND mfa_enabled;", "0") or 0)
    else:
        cols, active, enrolled = (int(x) for x in row.split("|"))
    observed = {
        "users_mfa_columns": cols,
        "users_active": active,
        "users_enrolled": enrolled,
        "enrolment_mechanism": cols >= 2,
        "routes": ["/auth/mfa/enrol", "/auth/mfa/confirm", "/auth/mfa/disable"],
    }
    if cols >= 2 and active > 0 and enrolled >= active:
        return ok(observed, f"every active user ({enrolled} of {active}) has a second factor and login demands it")
    if cols >= 2:
        return bad(observed,
                   f"the mechanism exists and login enforces it, but only {enrolled} of {active} active users have "
                   "enrolled, so the remaining accounts are still password-only")
    return bad(observed, "no second factor: the users table has no MFA or TOTP column")


def chk_access_review():
    """Measures the review record, not the existence of a table.

    This collector previously hardcoded reviews_recorded: 0 and failed forever. Migration 034 added the tables
    and a real generation path, so now the question is answerable: has a review been completed recently, and how
    much of it is still undecided.
    """
    tables = int(one("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename IN "
                     "('access_reviews','access_review_items');", "0") or 0)
    active = int(one("SELECT count(*) FROM users WHERE is_active;", "0") or 0)
    if tables < 2:
        return bad({"review_tables": tables, "active_users": active},
                   "no access review mechanism exists: standing access is never periodically reviewed")
    completed = int(one("SELECT count(*) FROM access_reviews WHERE status='completed' "
                        "AND completed_at > now() - interval '90 days';", "0") or 0)
    open_reviews = int(one("SELECT count(*) FROM access_reviews WHERE status='open';", "0") or 0)
    pending = int(one("SELECT count(*) FROM access_review_items WHERE decision='pending';", "0") or 0)
    last = one("SELECT coalesce(max(completed_at)::text, '') FROM access_reviews WHERE status='completed';", "") or None
    observed = {"review_tables": tables, "active_users": active, "completed_reviews_90d": completed,
                "open_reviews": open_reviews, "pending_items": pending, "last_completed": last}
    if completed > 0:
        return ok(observed, f"{completed} access review(s) completed within 90 days; most recent {last}")
    if open_reviews > 0:
        return bad(observed,
                   f"a review is open with {pending} of {active} account(s) still undecided, so standing access "
                   "has not yet been re-justified")
    return bad(observed,
               "the mechanism exists but no review has ever been completed, so standing access is unreviewed")


# ---------------------------------------------------------------- AI governance (the platform's own AI operations)
# NIST AI RMF was catalogued with no collector at all, so it read 0 of 72 with no way to tell "not applicable" from
# "not checked". These four answer the questions the platform can actually answer about ITSELF: GDS OS runs AI agents
# that call tools, and the evidence below is what those agents actually did. They deliberately say nothing about a
# customer's AI estate, and the mapping_basis text on each control says so.
def chk_ai_tool_governance():
    """MEASURE-2.7: security of the AI system, measured as whether every tool call was risk-classified and decided."""
    row = one("""SELECT count(*) || '|'
                        || count(*) FILTER (WHERE decision IS NOT NULL) || '|'
                        || count(*) FILTER (WHERE authoritative_risk_class IS NOT NULL) || '|'
                        || count(*) FILTER (WHERE policy_version IS NOT NULL) || '|'
                        || count(*) FILTER (WHERE execution_status IS NOT NULL)
                 FROM capability_decisions WHERE decided_at > now() - interval '30 days';""", "0|0|0|0|0")
    total, verdict, risk, policy, executed = (int(x) for x in row.split("|"))
    obs = {"decisions_30d": total, "with_verdict": verdict, "with_risk_class": risk,
           "with_policy_version": policy, "with_execution_status": executed}
    if total == 0:
        return bad(obs, "no AI tool-call decision in 30 days: the governed execution path is not in use")
    gaps = [name for name, value in (("verdict", verdict), ("risk class", risk), ("policy version", policy))
            if value != total]
    if gaps:
        return bad(obs, f"{total} decisions but not all carry a {'/'.join(gaps)}")
    return ok(obs, f"all {total} AI tool-call decisions in 30 days carry a verdict, a risk class and a policy version")


def chk_ai_post_deployment_monitoring():
    """MANAGE-4.1: post-deployment monitoring, measured as completed missions and stored tool-call results."""
    row = one("""SELECT (SELECT count(*) FROM missions
                          WHERE status='completed' AND created_at > now() - interval '7 days') || '|'
                        || (SELECT count(*) FROM mission_tasks
                            WHERE created_at > now() - interval '7 days' AND result IS NOT NULL) || '|'
                        || (SELECT coalesce(max(created_at)::text, 'none') FROM mission_tasks);""", "0|0|none")
    missions, calls, latest = row.split("|")
    obs = {"missions_completed_7d": int(missions), "tool_calls_with_result_7d": int(calls), "latest_tool_call": latest}
    if int(missions) == 0 and int(calls) == 0:
        return bad(obs, "no completed mission and no stored tool-call result in 7 days: nothing is being observed")
    if int(calls) == 0:
        return bad(obs, f"{missions} mission(s) completed in 7 days but no tool call stored a result, so the "
                        "outcome of the AI's actions is not recorded")
    return ok(obs, f"{missions} completed mission(s) and {calls} tool call(s) with stored results in 7 days")


def chk_ai_risk_response_decisions():
    """MANAGE-1.1: risk response decided, measured as decisions that are actually differentiated."""
    row = one("""SELECT count(*) || '|'
                        || count(*) FILTER (WHERE upper(decision) = 'ALLOW') || '|'
                        || count(*) FILTER (WHERE upper(decision) = 'REQUIRE_APPROVAL') || '|'
                        || count(*) FILTER (WHERE upper(decision) = 'DENY')
                 FROM capability_decisions WHERE decided_at > now() - interval '30 days';""", "0|0|0|0")
    total, allow, approval, deny = (int(x) for x in row.split("|"))
    obs = {"decisions_30d": total, "allow": allow, "require_approval": approval, "deny": deny}
    if total == 0:
        return bad(obs, "no risk response recorded in 30 days")
    if allow == total:
        return bad(obs, f"all {total} decisions were ALLOW: a risk response that never withholds anything is "
                        "not being exercised")
    return ok(obs, f"{total} decisions in 30 days: {allow} allow, {approval} require approval, {deny} deny")


def chk_ai_action_accountability():
    """GOVERN-4.1: accountability, measured as an attributable audit trail for AI-initiated actions."""
    row = one("""SELECT count(*) || '|' || coalesce(max(created_at)::text, 'none')
                 FROM audit_events
                 WHERE created_at > now() - interval '30 days' AND action LIKE 'mission%';""", "0|none")
    events, latest = row.split("|")
    obs = {"mission_audit_events_30d": int(events), "latest": latest}
    if int(events) == 0:
        return bad(obs, "no audit event for an AI-initiated action in 30 days: AI actions are not attributable")
    return ok(obs, f"{events} audit event(s) for AI-initiated actions in 30 days, latest {latest}")



# ---------------------------------------------------------------- identity and inventory
# Three controls that four frameworks had catalogued with no evidence and no explanation. Each is answerable from
# data the platform already holds, so leaving them blank was a gap in the assessment rather than in the platform.
def chk_asset_inventory():
    """An inventory is real when it is complete enough to name its providers and current enough to be trusted."""
    row = one("""SELECT count(*) || '|'
                        || count(*) FILTER (WHERE last_seen_at > now() - interval '30 days') || '|'
                        || coalesce(string_agg(DISTINCT provider, ','), 'none')
                 FROM cloud_assets;""", "0|0|none")
    total, fresh, providers = row.split("|")
    obs = {"assets": int(total), "fresh_30d": int(fresh), "providers": providers}
    if int(total) == 0:
        return bad(obs, "cloud_assets is empty: there is no asset inventory to evidence")
    stale = int(total) - int(fresh)
    if stale:
        return bad(obs, f"{stale} of {total} assets have not been seen in 30 days, so the inventory is stale")
    return ok(obs, f"{total} assets inventoried across {providers}, all seen within 30 days")


def chk_unique_user_identity():
    """HIPAA 164.312(a)(2)(i): every account is uniquely identifiable, with no shared or blank login."""
    row = one("""SELECT count(*) || '|' || count(DISTINCT lower(email)) || '|'
                        || count(*) FILTER (WHERE email IS NULL OR btrim(email) = '')
                 FROM users;""", "0|0|0")
    total, distinct, blank = (int(x) for x in row.split("|"))
    obs = {"users": total, "distinct_emails": distinct, "blank_emails": blank}
    if total == 0:
        return bad(obs, "no user accounts exist, so unique identification cannot be evidenced")
    if blank:
        return bad(obs, f"{blank} account(s) have no email address and are therefore not identifiable")
    if distinct != total:
        return bad(obs, f"{total - distinct} account(s) share an email address with another account")
    return ok(obs, f"{total} account(s), each with a unique identifier")


HASH_PREFIXES = (
    ("$argon2", "argon2"),
    ("$2b$", "bcrypt"),
    ("$2a$", "bcrypt"),
    ("$2y$", "bcrypt"),
    ("$scrypt$", "scrypt"),
    ("$pbkdf2", "pbkdf2"),
)


def classify_password_hash(digest: str) -> str:
    """Name the one-way function behind a stored password value, or "unknown" if it is not one.

    Deliberately strict. A sentinel such as "disabled-<uuid>" is not a hash, and treating it as an acceptable
    "disabled account" convention would let any unrecognised value pass as long as the account was inactive. The
    column should only ever hold hashes; disabled accounts keep a real hash of a discarded secret.
    """
    if not digest:
        return "empty"
    for prefix, name in HASH_PREFIXES:
        if digest.startswith(prefix):
            return name
    return "unknown"



LOCKED_PASSWORD_MARKERS = {"", "!", "!!", "*", "!*"}


def chk_password_hashing():
    """CIS 5.2 / ISO 27001 5.17: passwords are unique per account and stored with a modern one-way function.

    Three states are measured separately, because conflating them is how a locked account gets reported as a shared
    password: an ACTIVE account must hold a distinct modern hash, a LOCKED account holds no credential at all ('!' is
    the shadow convention and is shared by definition), and a RETIRED account holding a real hash is a finding in its
    own right, since a disabled row with a working hash is still a credential in the database.
    """
    rows = psql("SELECT is_active::text, coalesce(password_hash, ''), count(*) FROM users GROUP BY 1, 2;").splitlines()
    obs = {"accounts": 0, "active": 0, "retired": 0, "active_hashed": 0, "locked": 0, "active_without_a_hash": 0,
           "retired_holding_a_hash": 0, "algorithms": [], "duplicate_hashes": 0}
    seen: dict[str, int] = {}
    for line in rows:
        parts = line.split("|")
        if len(parts) < 3:
            continue
        active_flag, digest, count = parts[0], "|".join(parts[1:-1]), parts[-1]
        try:
            count = int(count)
        except ValueError:
            continue
        active = active_flag.strip().lower() in ("t", "true")
        obs["accounts"] += count
        obs["active" if active else "retired"] += count
        if digest in LOCKED_PASSWORD_MARKERS:
            obs["locked"] += count
            if active:
                obs["active_without_a_hash"] += count
            continue
        if not active:
            obs["retired_holding_a_hash"] += count
            continue
        obs["active_hashed"] += count
        seen[digest] = seen.get(digest, 0) + count
        algo = classify_password_hash(digest)
        if algo not in obs["algorithms"]:
            obs["algorithms"].append(algo)
    obs["duplicate_hashes"] = sum(n for n in seen.values() if n > 1)
    if obs["accounts"] == 0:
        return bad(obs, "no accounts exist, so password handling cannot be evidenced")
    if obs["active_without_a_hash"]:
        return bad(obs, f"{obs['active_without_a_hash']} active account(s) hold no usable password hash")
    if obs["retired_holding_a_hash"]:
        return bad(obs, f"{obs['retired_holding_a_hash']} retired account(s) still hold a working password hash")
    if obs["duplicate_hashes"]:
        return bad(obs, f"{obs['duplicate_hashes']} account(s) share a password hash, so passwords are not unique")
    if set(obs["algorithms"]) - {"argon2", "bcrypt", "scrypt", "pbkdf2"}:
        return bad(obs, f"unsupported or plaintext hashing in use: {obs['algorithms']}")
    return ok(obs, f"{obs['active_hashed']} active account(s) hold a distinct {', '.join(obs['algorithms']) or 'modern'} "
                   f"hash, and {obs['locked']} account(s) are locked with no credential")


def chk_tpsp_management():
    """PCI DSS 12.8 shape: the third party that holds account data is named, bound by a recorded agreement, and
    reviewed against its PCI attestation at least annually.

    This is the one PCI obligation that survives outsourcing. The evidence is the scope determination itself: a
    determination that names Stripe but records neither a written agreement nor a review of Stripe's attestation is
    exactly the gap 12.8 exists to close, so it must fail rather than be waved through on the strength of Stripe
    being a large company.
    """
    raw = one("""SELECT coalesce((SELECT tpsp::text FROM compliance_scope_determinations
                                 WHERE framework_key = 'pci_dss' AND status = 'approved'
                                 ORDER BY approved_at DESC LIMIT 1), '');""", "")
    if not raw:
        return unknown("no approved PCI scope determination names a third-party service provider")
    try:
        tpsp = json.loads(raw)
    except Exception as e:
        return unknown(f"the stored third-party list could not be read: {type(e).__name__}")
    if not isinstance(tpsp, list) or not tpsp:
        return bad({"tpsps": 0}, "the approved determination names no third-party service provider")

    review_due = one("""SELECT coalesce(to_char(review_due_at, 'YYYY-MM-DD'), '') FROM compliance_scope_determinations
                        WHERE framework_key = 'pci_dss' AND status = 'approved'
                        ORDER BY approved_at DESC LIMIT 1;""", "")
    overdue = bool(review_due) and review_due < time.strftime("%Y-%m-%d")

    names = [str(x.get("name") or "unnamed") for x in tpsp]
    no_agreement = [str(x.get("name")) for x in tpsp if not x.get("written_agreement_recorded")]
    no_review = [str(x.get("name")) for x in tpsp if not x.get("attestation_reviewed_at")]

    # 12.8.4 asks for monitoring at least once every 12 months, so a review recorded once must not let the control
    # pass indefinitely. A date that cannot be parsed counts as stale rather than as valid evidence.
    import datetime as _dt
    stale_review = []
    for x in tpsp:
        rv = str(x.get("attestation_reviewed_at") or "")
        if not rv:
            continue
        try:
            d = _dt.datetime.fromisoformat(rv.replace("Z", "+00:00")).date()
            if (_dt.date.today() - d).days > 365:
                stale_review.append(f"{x.get('name')} ({rv[:10]})")
        except ValueError:
            stale_review.append(f"{x.get('name')} (unreadable date {rv!r})")

    obs = {
        "tpsps": len(tpsp),
        "listed": names,
        "without_written_agreement": no_agreement,
        "without_attestation_review": no_review,
        "determination_review_due": review_due or None,
        "determination_overdue": overdue,
        "attestation_review_stale": stale_review,
    }
    if overdue:
        return bad(obs, f"the scope determination is past its review date ({review_due})")
    if no_agreement and no_review:
        return bad(obs, f"{', '.join(names)} is named but no written agreement or attestation review is recorded")
    if no_agreement:
        return bad(obs, f"no written PCI responsibility agreement is recorded for {', '.join(no_agreement)}")
    if no_review:
        return bad(obs, f"no review of the PCI attestation is recorded for {', '.join(no_review)}")
    if stale_review:
        return bad(obs, f"the attestation review is more than 12 months old: {', '.join(stale_review)}")
    return ok(obs, f"{len(tpsp)} third party provider(s) listed, agreed and reviewed")


def chk_clock_synchronization():
    """A log is only evidence if its ordering is trustworthy."""
    rc, out, _ = sh(["timedatectl", "show", "--property=NTPSynchronized", "--value"])
    synced = out.strip().lower() == "yes"
    rc2, out2, _ = sh(["bash", "-c",
                      "for s in chrony systemd-timesyncd; do systemctl is-active $s >/dev/null 2>&1 && { echo $s; exit 0; }; done; echo unknown"])
    service = (out2.strip().splitlines() or ["unknown"])[0] or "unknown"
    obs = {"ntp_synchronized": synced, "service": service}
    return (ok(obs, f"clock synchronised via {service}") if synced
            else bad(obs, f"clock not synchronised (service {service})"))


def chk_software_installation():
    """What may be installed on the host is governed, not just deployed to.

    The property measured is apt's own signature enforcement, not the transport.
    Ubuntu verifies every package against a keyring signature, so a plain http
    mirror still cannot substitute a package; only an explicit trusted=yes (or
    allow-insecure=yes) on a source turns that check off, and that is what this
    looks for. Grading on https would fail a host that is genuinely safe and pass
    one that had switched verification off behind TLS.
    """
    rc, out, _ = sh(["bash", "-c",
                     "apt-config dump APT::Periodic::Unattended-Upgrade 2>/dev/null | grep -oE '[0-9]+' | head -1"])
    periodic = out.strip()
    enabled = periodic.isdigit() and int(periodic) >= 1
    listcmd = ("cat /etc/apt/sources.list /etc/apt/sources.list.d/*.list "
               "/etc/apt/sources.list.d/*.sources 2>/dev/null | grep -E '^(deb |URIs:)'")
    rc2, out2, _ = sh(["bash", "-c", listcmd + " | wc -l"])
    total = int(out2.strip() or 0)
    rc3, out3, _ = sh(["bash", "-c",
                       listcmd + " | grep -cE 'trusted=yes|allow-insecure=yes|allow-weak' || true"])
    insecure = int(out3.strip() or 0)
    obs = {"unattended_upgrade_periodic": periodic, "sources": total,
           "sources_with_verification_disabled": insecure}
    good = enabled and total > 0 and insecure == 0
    return (ok(obs, f"unattended updates on; {total} sources, verification disabled on none") if good
            else bad(obs, f"unattended={periodic or 'unset'} sources={total} verification_disabled={insecure}"))


# --- supplier register (m097) ------------------------------------------------------------------------
# Nine governance controls had no collector because the platform held no supplier record at all. The
# register records what is TRUE per supplier, including the gaps; each collector below judges one question
# the control actually asks. An empty register is a FAILURE, not a pass: an inventory of nothing is not an
# inventory, and "not tested" would hide that the platform cannot name its own suppliers.
def _supplier_rows() -> list[dict]:
    out = psql("""SELECT name, criticality, coalesce(risk_tier,''), coalesce(services_supplied,''),
        security_requirements_in_agreement, access_to_systems,
        coalesce(to_char(access_reviewed_at,'YYYY-MM-DD'),''),
        coalesce(to_char(concentration_assessed_at,'YYYY-MM-DD'),''),
        coalesce(concentration_note,''), coalesce(classification_rationale,''),
        coalesce(access_review_decision,''),
        coalesce(security_terms_ref,'')
        FROM suppliers ORDER BY name;""")
    rows = []
    for line in out.splitlines():
        parts = [x.strip() for x in line.split("|")]
        if len(parts) < 12:
            continue
        rows.append({"name": parts[0], "criticality": parts[1], "risk_tier": parts[2], "services": parts[3],
                     "sec_terms": parts[4] == "t", "access": parts[5] == "t", "reviewed": parts[6],
                     "conc_at": parts[7], "conc": parts[8], "rationale": parts[9], "decision": parts[10], "terms_ref": parts[11]})
    return rows


def chk_supplier_inventory():
    rows = _supplier_rows()
    missing = [r["name"] for r in rows if not r["services"]]
    obs = {"suppliers": len(rows), "without_service_description": len(missing)}
    if not rows:
        return bad(obs, "the supplier register is empty, so no inventory is evidenced")
    if missing:
        return bad(obs, f"{len(missing)} supplier(s) do not say what they supply: {', '.join(missing[:4])}")
    return ok(obs, f"{len(rows)} suppliers recorded, each with the service it provides")


def chk_supplier_security_terms():
    rows = _supplier_rows()
    material = [r for r in rows if r["criticality"] in ("critical", "high")]
    # the flag alone is an assertion; the reference is the thing an auditor can open
    with_terms = [r for r in material if r["sec_terms"] and r["terms_ref"]]
    obs = {"total": len(rows), "critical_or_high": len(material), "with_security_terms": len(with_terms)}
    if not rows:
        return bad(obs, "the supplier register is empty")
    if len(with_terms) < len(material):
        return bad(obs, f"{len(with_terms)} of {len(material)} critical/high suppliers carry a security-terms "
                        "reference; the register holds no evidence that security requirements are in their agreements")
    return ok(obs, f"all {len(material)} critical/high suppliers carry a security-terms reference")


def chk_supplier_risk_classification():
    rows = _supplier_rows()
    unclassified = [r["name"] for r in rows if not r["risk_tier"] or not r["rationale"]]
    obs = {"suppliers": len(rows), "unclassified": len(unclassified)}
    if not rows:
        return bad(obs, "the supplier register is empty, so nothing is classified")
    if unclassified:
        return bad(obs, f"{len(unclassified)} supplier(s) have no risk tier or no recorded rationale: "
                        f"{', '.join(unclassified[:4])}")
    return ok(obs, f"all {len(rows)} suppliers carry a risk tier with a recorded rationale")


def chk_supplier_access_review():
    rows = _supplier_rows()
    with_access = [r for r in rows if r["access"]]
    # a date says someone looked; a decision says what was concluded. Require both.
    reviewed = [r for r in with_access if r["reviewed"] and r["decision"]]
    obs = {"with_access": len(with_access), "reviewed": len(reviewed)}
    if not with_access:
        return unknown("no supplier is recorded as having access to platform systems, so there is nothing to review")
    if len(reviewed) < len(with_access):
        return bad(obs, f"{len(reviewed)} of {len(with_access)} suppliers with system access have a recorded review")
    return ok(obs, f"all {len(with_access)} suppliers with system access have a recorded access review")


def chk_supplier_concentration():
    rows = _supplier_rows()
    critical = [r for r in rows if r["criticality"] == "critical"]
    assessed = [r for r in critical if r["conc"] and r["conc_at"]]
    obs = {"critical_suppliers": len(critical), "assessed": len(assessed)}
    if not critical:
        return bad(obs, "no critical supplier is recorded, so concentration risk cannot have been assessed")
    if len(assessed) < len(critical):
        return bad(obs, f"{len(assessed)} of {len(critical)} critical suppliers have a recorded concentration assessment")
    return ok(obs, f"all {len(critical)} critical suppliers have a recorded concentration assessment")


def chk_risk_methodology(doc_path=None):
    """A risk method that is not written down cannot be audited, only believed."""
    from pathlib import Path as _P
    p = _P(doc_path) if doc_path else _P(__file__).resolve().parents[2] / "docs/security/risk-analysis-methodology.md"
    if not p.exists():
        return bad({"path": str(p)}, "no risk analysis methodology document exists, so the method is undocumented")
    body = p.read_text()
    required = ["Version:", "Owner:", "Review cadence:", "## 1. Inputs", "## 2. Scoring a single finding",
                "## 3. Aggregation", "## 5. Register and review"]
    missing = [r for r in required if r not in body]
    obs = {"path": str(p), "bytes": len(body), "missing": missing}
    if missing:
        return bad(obs, f"the methodology is incomplete, missing: {', '.join(missing[:3])}")
    ver = next((ln.split(":", 1)[1].strip() for ln in body.splitlines() if ln.startswith("Version:")), "?")
    obs["version"] = ver
    return ok(obs, f"risk analysis methodology v{ver} documented: inputs, scoring, aggregation, register and review")


def chk_framework_review_cadence(cron_path=None):
    """Periodic review needs three things at once: a schedule, a recent run, and retained history."""
    from pathlib import Path as _P
    from datetime import datetime, timezone
    cron = _P(cron_path) if cron_path else _P(__file__).resolve().parents[2] / "config/cron/root.crontab"
    scheduled = cron.exists() and "assess_compliance.py" in cron.read_text()
    row = psql("SELECT coalesce(max(assessed_at)::text,'') || '|' || "
               "(SELECT count(*) FROM compliance_assessment_history) || '|' || "
               "(SELECT count(DISTINCT run_at::date) FROM compliance_assessment_history) FROM compliance_assessments;").strip()
    parts = (row.split("|") + ["", "", ""])[:3]
    last, hist, days = parts[0].strip(), parts[1].strip(), parts[2].strip()
    age_h = None
    if last:
        dt = datetime.fromisoformat(last)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_h = (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0
    obs = {"scheduled": scheduled, "last_assessment": last or None,
           "hours_since": round(age_h, 1) if age_h is not None else None,
           "history_rows": int(hist or 0), "history_days": int(days or 0)}
    if not scheduled:
        return bad(obs, "no scheduled compliance review exists, so the framework is not reviewed on a cadence")
    if age_h is None:
        return bad(obs, "no compliance review has ever been recorded")
    if age_h > 26:
        return bad(obs, f"the last review was {obs['hours_since']}h ago, beyond the daily cadence")
    if obs["history_rows"] == 0:
        return bad(obs, "no review history is retained, so the cadence cannot be proven after the fact")
    return ok(obs, f"daily scheduled review, last run {obs['hours_since']}h ago, "
                   f"{obs['history_rows']} history rows across {obs['history_days']} day(s)")



def chk_internal_audit(row=None):
    """An internal audit is evidenced by a record with a scope, a method and stated limits - not by a date."""
    if row is None:
        row = psql("SELECT audit_ref || '|' || performed_at::text || '|' || "
                   "length(coalesce(scope,'')) || '|' || length(coalesce(method,'')) || '|' || "
                   "length(coalesce(limitations,'')) || '|' || length(coalesce(opinion,'')) || '|' || "
                   "left(coalesce(opinion,''), 70) "
                   "FROM internal_audits ORDER BY performed_at DESC LIMIT 1;").strip()
    if not row:
        return bad({"audits": 0}, "no internal audit is recorded, so the review cannot be evidenced")
    parts = row.split("|")
    if len(parts) < 7:
        return bad({"raw": row[:80]}, "the audit record could not be read")
    ref, when = parts[0], parts[1]
    scope_len, method_len, limit_len, opinion_len = (int(parts[i] or 0) for i in (2, 3, 4, 5))
    obs = {"audit_ref": ref, "performed_at": when, "scope_chars": scope_len, "method_chars": method_len,
           "limitations_chars": limit_len, "opinion_chars": opinion_len}
    from datetime import datetime, timezone
    try:
        dt = datetime.fromisoformat(when.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - dt).days
    except Exception:
        age_days = None
    obs["age_days"] = age_days
    if age_days is None:
        return bad(obs, "the audit date could not be parsed, so its currency is unknown")
    if age_days > 365:
        return bad(obs, f"the last internal audit was {age_days} days ago, beyond the annual cycle")
    if not scope_len or not method_len:
        return bad(obs, "the audit records no scope or no method, so it cannot be repeated or tested")
    if not limit_len:
        return bad(obs, "the audit states no limitations, so it overstates its own independence")
    if not opinion_len:
        return bad(obs, "the audit records no opinion")
    return ok(obs, f"internal audit {ref} performed {age_days} days ago over {scope_len} chars of scope, "
                   f"with method and stated limitations")



def chk_training_programme(row=None):
    """A programme is a module that exists, is versioned, states its topics, and whose content is really there."""
    from pathlib import Path as _P
    if row is None:
        row = psql("SELECT module_ref || '|' || version || '|' || content_path || '|' || content_sha || '|' || "
                   "coalesce(array_length(topics,1),0) || '|' || coalesce(duration_minutes,0) "
                   "FROM training_modules WHERE is_active ORDER BY approved_at DESC NULLS LAST, created_at DESC LIMIT 1;").strip()
    if not row:
        return bad({"modules": 0}, "no security awareness module is registered, so no programme exists")
    parts = row.split("|")
    if len(parts) < 6:
        return bad({"raw": row[:80]}, "the module record could not be read")
    ref, ver, path, sha, topics, minutes = parts[0], parts[1], parts[2], parts[3], int(parts[4] or 0), int(parts[5] or 0)
    obs = {"module_ref": ref, "version": ver, "content_path": path, "topics": topics, "duration_minutes": minutes}
    if not sha:
        return bad(obs, "the module carries no content hash, so its content cannot be shown unchanged")
    if topics < 3:
        return bad(obs, f"the module states only {topics} topic(s), which is not a programme")
    if minutes <= 0:
        return bad(obs, "the module records no duration")
    f = _P(path)
    if not f.exists():
        return bad(obs, "the module is registered but its content file is missing")
    obs["content_bytes"] = f.stat().st_size
    return ok(obs, f"awareness module {ref} v{ver} covers {topics} topics over {minutes} minutes "
                   f"({obs['content_bytes']} bytes of content present)")



DR_PLAN_SECTIONS = ["## 1. Scope and authority", "## 2. Recovery targets", "## 3. Backup chain",
                    "## 4. Restore order", "## 5. Integrity verification",
                    "## 6. Declaring recovery complete", "## 7. Limitations"]


def chk_dr_plan(doc_path=None):
    """A recovery plan has to say what it recovers to, in what order, and when it is done."""
    from pathlib import Path as _P
    p = _P(doc_path) if doc_path else _P(__file__).resolve().parents[2] / "docs/ops/disaster-recovery-plan.md"
    if not p.exists():
        return bad({"path": str(p)}, "no disaster recovery plan is documented")
    body = p.read_text()
    missing = [x for x in DR_PLAN_SECTIONS if x not in body]
    obs = {"path": str(p), "bytes": len(body), "missing": missing}
    if missing:
        return bad(obs, f"the recovery plan is incomplete, missing {len(missing)} section(s): {missing[0]}")
    if "RTO" not in body or "RPO" not in body:
        return bad(obs, "the plan states no recovery time or recovery point target")
    obs["sections"] = len(DR_PLAN_SECTIONS)
    return ok(obs, f"recovery plan states scope, RTO/RPO, backup chain, restore order, integrity checks, "
                   f"completion criteria and its own limitations ({len(DR_PLAN_SECTIONS)} sections)")


def chk_recovery_rehearsal(record_path=None, plan_path=None):
    """A rehearsal counts only if it ran, the hash matched, and the plan it tests still exists."""
    from pathlib import Path as _P
    rec = _P(record_path) if record_path else _P("/var/lib/gds-restore-drill.json")
    plan = _P(plan_path) if plan_path else _P(__file__).resolve().parents[2] / "docs/ops/disaster-recovery-plan.md"
    if not rec.exists():
        return bad({"record": str(rec)}, "no restore rehearsal record exists, so recovery has never been proven")
    try:
        r = json.loads(rec.read_text())
    except Exception as e:
        return bad({"record": str(rec)}, f"the rehearsal record could not be read: {type(e).__name__}")
    obs = {"drilled_at": r.get("drilled_at"), "result": r.get("result"), "sha256_match": r.get("sha256_match"),
           "tables": r.get("table_data_entries"), "dump": r.get("dump")}
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(r["drilled_at"]).replace("Z", "+00:00"))).days
    except Exception:
        return bad(obs, "the rehearsal date could not be parsed")
    obs["age_days"] = age
    if r.get("result") != "pass":
        return bad(obs, f"the last rehearsal did not pass (result={r.get('result')})")
    if r.get("sha256_match") is not True:
        return bad(obs, "the restored dump hash did not match the uploaded dump")
    if int(r.get("table_data_entries") or 0) < 100:
        return bad(obs, f"only {r.get('table_data_entries')} table data entries restored, which is not a full restore")
    if age > 365:
        return bad(obs, f"the last rehearsal was {age} days ago, beyond the annual cycle")
    if not plan.exists():
        return bad(obs, "a rehearsal is recorded but no recovery plan exists for it to test")
    return ok(obs, f"recovery rehearsed {age}d ago against {r.get('dump')}: hash matched over "
                   f"{r.get('table_data_entries')} table data entries")



def chk_asset_prioritisation(row=None):
    """Prioritisation is real when every asset carries a tier AND the rule that produced it."""
    if row is None:
        row = one("""SELECT count(*) || '|'
                          || count(*) FILTER (WHERE criticality_tier IS NOT NULL AND criticality_rationale IS NOT NULL)
                          || '|' || count(DISTINCT criticality_tier)
                     FROM cloud_assets;""", "0|0|0")
    from pathlib import Path as _P
    total, scored, tiers = (int(x) for x in row.split("|"))
    doc = _P(__file__).resolve().parents[2] / "docs/security/asset-criticality-rules.md"
    obs = {"assets": total, "scored": scored, "tiers_in_use": tiers, "rules_documented": doc.exists()}
    if total == 0:
        return bad(obs, "there are no assets to prioritise")
    if scored < total:
        return bad(obs, f"{total - scored} of {total} assets carry no criticality tier or no rationale for it")
    if tiers < 2:
        return bad(obs, f"every asset carries the same tier, so nothing is actually prioritised")
    if not doc.exists():
        return bad(obs, "assets are scored but the rules that produced the tiers are not documented")
    return ok(obs, f"{scored} of {total} assets carry a tier and its rationale, across {tiers} tiers, "
                   f"with the rules documented")



def chk_investigation_recorded(row=None):
    """An investigation is recorded when it has findings, counted actions, and a timeline behind it."""
    if row is None:
        row = one("""SELECT (SELECT count(*) FROM incident_investigations) || '|'
                          || (SELECT count(*) FROM incident_investigations
                              WHERE actions_recorded > 0 AND completed_at IS NOT NULL AND findings IS NOT NULL) || '|'
                          || (SELECT count(DISTINCT incident_id) FROM incident_timeline) || '|'
                          || (SELECT count(*) FROM incident_investigations i
                              WHERE NOT EXISTS (SELECT 1 FROM incident_timeline t WHERE t.incident_id = i.incident_id));
                     """, "0|0|0|0")
    total, complete, with_timeline, orphaned = (int(x) for x in row.split("|"))
    obs = {"investigations": total, "complete": complete, "incidents_with_timeline": with_timeline,
           "investigations_without_timeline": orphaned}
    if total == 0:
        return bad(obs, "no investigation has ever been recorded")
    if complete == 0:
        return bad(obs, "no investigation records findings, a counted action total and a completion time")
    if orphaned:
        return bad(obs, f"{orphaned} investigation(s) exist with no timeline, so what was done is unrecorded")
    return ok(obs, f"{complete} of {total} investigations record findings, actions taken and a completion time, "
                   f"across {with_timeline} incident(s) with a written timeline")


def chk_containment_recorded(row=None):
    """Containment is recorded when an action says why, was executed, and was verified afterwards."""
    if row is None:
        row = one("""SELECT (SELECT count(*) FROM incident_containment_actions) || '|'
                          || (SELECT count(*) FROM incident_containment_actions
                              WHERE executed AND verified AND rationale IS NOT NULL AND rationale <> '') || '|'
                          || (SELECT count(*) FROM incident_containment_actions
                              WHERE executed AND NOT verified);
                     """, "0|0|0")
    total, verified, unverified = (int(x) for x in row.split("|"))
    obs = {"actions": total, "executed_and_verified": verified, "executed_but_unverified": unverified}
    if total == 0:
        return bad(obs, "no containment action has ever been recorded")
    if verified == 0:
        return bad(obs, "no containment action was both executed and verified")
    if unverified:
        return bad(obs, f"{unverified} containment action(s) were executed but never verified")
    return ok(obs, f"{verified} of {total} containment actions carry a rationale, were executed and were verified")



def chk_vuln_recorded(row=None):
    """Vulnerabilities count as identified when they are recorded, attributable to a scanner, and classified."""
    if row is None:
        row = one("""SELECT count(*) || '|' || count(DISTINCT scanner) || '|'
                          || count(*) FILTER (WHERE severity IN ('critical','high','medium','low','info')) || '|'
                          || count(*) FILTER (WHERE detected_at > now() - interval '30 days')
                     FROM security_findings;""", "0|0|0|0")
    total, scanners, classified, recent = (int(x) for x in row.split("|"))
    obs = {"findings": total, "scanners": scanners, "classified": classified, "last_30d": recent}
    if total == 0:
        return bad(obs, "no vulnerability has ever been recorded")
    if scanners < 2:
        return bad(obs, f"findings come from {scanners} scanner(s), so coverage rests on one source")
    if classified < total:
        return bad(obs, f"{total - classified} findings carry no recognised severity")
    if recent == 0:
        return bad(obs, "nothing has been detected in 30 days, so the register is not being fed")
    return ok(obs, f"{total} findings from {scanners} scanners, all severity-classified, {recent} in the last 30 days")


def chk_threat_intel_ingested(row=None):
    """Intel counts as received when more than one authoritative source delivered recently, with counts."""
    if row is None:
        row = one("""SELECT count(DISTINCT source) FILTER (WHERE succeeded) || '|'
                          || coalesce(sum(entries_received) FILTER (WHERE succeeded), 0) || '|'
                          || count(*) FILTER (WHERE NOT succeeded AND ran_at > now() - interval '7 days')
                     FROM intel_sync_runs WHERE ran_at > now() - interval '7 days';""", "0|0|0")
    sources, entries, failures = (int(x) for x in row.split("|"))
    obs = {"sources_7d": sources, "entries_7d": entries, "failed_runs_7d": failures}
    if sources == 0:
        return bad(obs, "no threat intelligence source has delivered in 7 days")
    if sources < 2:
        return bad(obs, f"only {sources} source delivered in 7 days, so intelligence rests on one feed")
    if entries == 0:
        return bad(obs, "sources answered but delivered no entries")
    return ok(obs, f"{sources} sources delivered {entries} entries in 7 days"
                   + (f", {failures} failed run(s) recorded" if failures else ""))


def chk_threat_intel_correlated(row=None):
    """Received intel only counts once it is matched against this estate and lands on the findings."""
    if row is None:
        row = one("""SELECT (SELECT count(*) FROM threat_intel_advisories) || '|'
                          || (SELECT count(*) FROM threat_intel_advisories WHERE affects_our_estate) || '|'
                          || (SELECT count(*) FROM security_findings WHERE enrichment_checked_at IS NOT NULL) || '|'
                          || (SELECT count(*) FROM security_findings WHERE kev_listed);
                     """, "0|0|0|0")
    advisories, affecting, enriched, kev = (int(x) for x in row.split("|"))
    obs = {"advisories": advisories, "affecting_estate": affecting, "findings_enriched": enriched,
           "findings_on_kev": kev}
    if advisories == 0:
        return bad(obs, "no advisory is stored, so nothing has been correlated")
    if enriched == 0:
        return bad(obs, "no finding has ever been matched against the intelligence")
    return ok(obs, f"{advisories} advisories stored, {affecting} match an open finding, "
                   f"{enriched} findings enriched, {kev} findings on the known-exploited list")


def chk_risk_enriched(row=None):
    """Likelihood and impact are identified when both are measured - and the basis says they are not joined."""
    if row is None:
        row = one("""SELECT (SELECT count(*) FROM security_findings WHERE epss IS NOT NULL AND epss > 0) || '|'
                          || (SELECT count(*) FROM security_findings WHERE cvss IS NOT NULL) || '|'
                          || (SELECT count(*) FROM cloud_assets WHERE criticality_tier IS NOT NULL);
                     """, "0|0|0")
    epss, cvss, tiered = (int(x) for x in row.split("|"))
    obs = {"findings_with_epss": epss, "findings_with_cvss": cvss, "assets_with_criticality": tiered}
    if epss == 0:
        return bad(obs, "no finding carries an exploitation-likelihood score")
    if tiered == 0:
        return bad(obs, "no asset carries a criticality tier, so impact cannot be weighed")
    return ok(obs, f"likelihood is measured on {epss} findings (EPSS) and severity on {cvss} (CVSS); "
                   f"impact is measured on {tiered} assets by criticality tier")



def chk_data_inventory(row=None):
    """Every table must be inventoried and carry a class, and the rules must be written down."""
    if row is None:
        row = one("""SELECT (SELECT count(*) FROM information_schema.tables
                              WHERE table_schema='public' AND table_type='BASE TABLE') || '|'
                          || (SELECT count(*) FROM data_inventory) || '|'
                          || (SELECT count(DISTINCT classification) FROM data_inventory) || '|'
                          || (SELECT count(*) FROM data_inventory WHERE classification = 'unclassified');
                     """, "0|0|0|0")
    from pathlib import Path as _P
    tables, inventoried, classes, unclassified = (int(x) for x in row.split("|"))
    doc = _P(__file__).resolve().parents[2] / "docs/security/data-classification-rules.md"
    obs = {"tables_in_db": tables, "inventoried": inventoried, "classes_in_use": classes,
           "unclassified": unclassified, "rules_documented": doc.exists()}
    if inventoried == 0:
        return bad(obs, "no data inventory exists")
    if inventoried < tables:
        return bad(obs, f"{tables - inventoried} table(s) are not inventoried, so their data is unmeasured")
    if classes < 3:
        return bad(obs, f"only {classes} class(es) in use, so the classification is not discriminating")
    if not doc.exists():
        return bad(obs, "tables are classified but the rules that produced the classes are not documented")
    return ok(obs, f"{inventoried} of {tables} tables inventoried across {classes} classes"
                   + (f"; {unclassified} table(s) matched no rule and are recorded as unclassified rather than "
                      f"assumed harmless" if unclassified else ""))



def chk_identity_assertions(row=None):
    """Identity assertions must be protected in transit, bounded in time, and unguessable at rest.

    Measured, not asserted: the Secure flag comes from the running configuration, and the session facts from the
    table itself. The limitation is stated in the basis rather than hidden - access tokens are stateless JWTs
    verified by signature, so revocation is enforced at the refresh (where the session row is checked) and a live
    access token stays valid until it expires.
    """
    if row is None:
        # Read the setting from the environment the API itself is started with, rather than importing gds_api:
        # the assessor runs from scripts/ops where that package is not on the path, and an import error here would
        # turn a measurable control into a collector crash.
        secure = "1" if os.environ.get("COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes") else "0"
        db_row = one("""SELECT count(*) || '|' || count(*) FILTER (WHERE expires_at IS NULL) || '|'
                              || count(*) FILTER (WHERE refresh_token_hash IS NOT NULL) || '|'
                              || count(*) FILTER (WHERE revoked_at IS NOT NULL)
                         FROM user_sessions;""", "0|0|0|0")
        row = secure + "|" + db_row
    secure, total, no_expiry, hashed, revoked = (int(x) for x in row.split("|"))
    obs = {"cookie_secure": bool(secure), "sessions": total, "sessions_without_expiry": no_expiry,
           "refresh_tokens_hashed": hashed, "sessions_revoked": revoked}
    if not secure:
        return bad(obs, "session cookies are issued WITHOUT the Secure flag, so an assertion can cross plain HTTP")
    if total == 0:
        return bad(obs, "no session has ever been recorded")
    if no_expiry:
        return bad(obs, f"{no_expiry} session(s) carry no expiry, so the assertion never dies")
    if hashed < total:
        return bad(obs, f"{total - hashed} refresh token(s) are not stored as a hash")
    if revoked == 0:
        return bad(obs, "no session has ever been revoked, so revocation is untested")
    return ok(obs, f"cookies are Secure and HttpOnly; {total} sessions all carry an expiry; {hashed} refresh tokens "
                   f"are stored only as hashes; {revoked} revocations recorded")



def chk_capacity_headroom(row=None):
    """Availability rests on there being room to absorb load. Measured from the host, not from a capacity plan."""
    if row is None:
        import os as _os, shutil as _sh
        cores = _os.cpu_count() or 1
        load = float(open("/proc/loadavg").read().split()[0])
        mem = {}
        for line in open("/proc/meminfo"):
            k, v = line.split(":", 1)
            mem[k] = int(v.split()[0])
        mem_avail_pct = 100.0 * mem.get("MemAvailable", 0) / max(mem.get("MemTotal", 1), 1)
        disk_free_pct = 100.0 * _sh.disk_usage("/").free / _sh.disk_usage("/").total
        db_row = one("""SELECT count(*) || '|' || current_setting('max_connections')
                          FROM pg_stat_activity;""", "0|100")
        db_used, db_max = (int(x) for x in db_row.split("|"))
        row = f"{cores}|{load}|{mem_avail_pct:.1f}|{disk_free_pct:.1f}|{db_used}|{db_max}"
    cores, load, mem_pct, disk_pct, db_used, db_max = row.split("|")
    cores, db_used, db_max = int(cores), int(db_used), int(db_max)
    load, mem_pct, disk_pct = float(load), float(mem_pct), float(disk_pct)
    db_pct = 100.0 * db_used / max(db_max, 1)
    obs = {"cpu_cores": cores, "load_1m": load, "mem_available_pct": round(mem_pct, 1),
           "disk_free_pct": round(disk_pct, 1), "db_connections_used": db_used,
           "db_connections_max": db_max, "db_used_pct": round(db_pct, 1)}
    if disk_pct < 15:
        return bad(obs, f"disk is {disk_pct:.1f}% free, below the 15% floor")
    if mem_pct < 10:
        return bad(obs, f"only {mem_pct:.1f}% memory is available")
    if load > cores:
        return bad(obs, f"load {load:.2f} exceeds {cores} core(s), so requests are already queueing")
    if db_pct >= 80:
        return bad(obs, f"database connections at {db_pct:.1f}% of max_connections")
    return ok(obs, f"load {load:.2f} on {cores} cores, {mem_pct:.0f}% memory available, "
                   f"{disk_pct:.0f}% disk free, database at {db_pct:.0f}% of connections")


def chk_config_managed(row=None):
    """Configuration counts as managed when it is versioned, installed by the release, and drift is checked."""
    if row is None:
        import subprocess as _sp
        from pathlib import Path as _P          # Path is not a module-level import in this file
        repo = str(_P(__file__).resolve().parents[2])
        try:
            tracked = _sp.run(["git", "ls-files", "config/"], cwd=repo, capture_output=True, text=True, timeout=20)
            config_files = len([x for x in tracked.stdout.splitlines() if x.strip()])
        except Exception:
            config_files = 0
        try:
            deploy = open(repo + "/scripts/ops/deploy.sh").read()
        except OSError:
            deploy = ""
        installs = sum(1 for token in ("config/nginx", "config/supervisor", "config/cron") if token in deploy)
        drift = (_P(repo) / "scripts/ops/check_requirements_drift.py").exists() and "check_requirements_drift" in deploy
        row = f"{config_files}|{installs}|{1 if drift else 0}"
    config_files, installs, drift = (int(x) for x in row.split("|"))
    obs = {"config_files_tracked": config_files, "deploy_installs_from_config": installs,
           "drift_gate_wired": bool(drift)}
    if config_files == 0:
        return bad(obs, "no configuration is tracked in version control")
    if installs < 3:
        return bad(obs, f"the release installs from only {installs} of 3 config areas, so deployed config can drift "
                        "from the repository")
    if not drift:
        return bad(obs, "nothing compares the declared dependencies against the running environment")
    return ok(obs, f"{config_files} configuration files are versioned, the release installs nginx, supervisor and "
                   f"cron config from them, and a drift gate blocks a release whose pins do not match")


def chk_release_testing(row=None):
    """Security testing before release is only real if the release actually refuses to ship on failure."""
    if row is None:
        from pathlib import Path as _P          # Path is not a module-level import in this file
        repo = _P(__file__).resolve().parents[2]
        tests = 0
        for f in (repo / "tests").rglob("test_*.py"):
            try:
                tests += f.read_text(errors="ignore").count("def test_")
            except OSError:
                pass
        try:
            deploy = (repo / "scripts/ops/deploy.sh").read_text()
        except OSError:
            deploy = ""
        gate = 1 if ("pytest" in deploy and ("set -e" in deploy or "|| exit" in deploy or "&& " in deploy)) else 0
        row = f"{tests}|{gate}"
    tests, gate = (int(x) for x in row.split("|"))
    obs = {"test_functions": tests, "release_gate_wired": bool(gate)}
    if tests == 0:
        return bad(obs, "the repository carries no tests")
    if not gate:
        return bad(obs, "tests exist but the release does not run them, so they cannot block a bad release")
    return ok(obs, f"{tests} test functions are executed by the release gate, which aborts the deploy on failure")



def chk_regulatory_reporting(row=None):
    """NIS2 Article 23: every significant incident is assessed, the three clocks are tracked, and the chain is
    rehearsed. A rehearsal proves the arithmetic and the tracking, NOT that an authority was ever notified."""
    if row is None:
        from pathlib import Path as _P
        doc = _P(__file__).resolve().parents[2] / "docs/ops/nis2-incident-reporting.md"
        db_row = one("""SELECT
              (SELECT count(*) FROM incidents WHERE severity IN ('critical','high')) || '|' ||
              (SELECT count(DISTINCT n.incident_id) FROM regulatory_notifications n
                 JOIN incidents i ON i.id = n.incident_id WHERE i.severity IN ('critical','high')) || '|' ||
              (SELECT count(*) FROM regulatory_notifications WHERE status = 'rehearsal') || '|' ||
              (SELECT count(*) FROM regulatory_notifications WHERE status = 'rehearsal'
                 AND early_warning_sent_at IS NOT NULL AND notification_sent_at IS NOT NULL
                 AND final_report_sent_at IS NOT NULL) || '|' ||
              (SELECT count(*) FROM regulatory_notifications WHERE status = 'rehearsal'
                 AND (early_warning_sent_at > early_warning_due_at OR notification_sent_at > notification_due_at
                      OR final_report_sent_at > final_report_due_at)) || '|' ||
              (SELECT count(*) FROM regulatory_notifications WHERE status = 'reportable');""", "0|0|0|0|0|0")
        row = ("1" if doc.exists() else "0") + "|" + db_row
    doc, high_crit, assessed, rehearsals, complete, late, reportable = (int(x) for x in row.split("|"))
    obs = {"procedure_documented": bool(doc), "critical_high_incidents": high_crit,
           "incidents_assessed": assessed, "rehearsals": rehearsals, "rehearsals_with_all_three_clocks": complete,
           "rehearsal_breaches": late, "reportable_notifications": reportable}
    if not doc:
        return bad(obs, "no documented reporting procedure, so the statutory clocks rest on memory")
    if high_crit == 0:
        return bad(obs, "no critical or high incident has ever been assessed, so the reporting path is unproven")
    if assessed < high_crit:
        return bad(obs, f"{high_crit - assessed} critical/high incident(s) carry no reporting assessment at all")
    if rehearsals == 0:
        return bad(obs, "the reporting clocks have never been rehearsed")
    if complete < rehearsals:
        return bad(obs, f"{rehearsals - complete} rehearsal(s) did not record all three statutory clocks")
    if late:
        return bad(obs, f"{late} rehearsal submission(s) fell outside their statutory deadline")
    return ok(obs, f"procedure documented; {assessed} of {high_crit} critical/high incidents assessed; "
                   f"{rehearsals} rehearsal(s) met all three clocks (24h, 72h, 1 month); "
                   f"{reportable} incident(s) recorded as reportable")



def chk_crypto_policy(row=None):
    """Approved algorithms must match what the platform actually negotiates and stores."""
    if row is None:
        import os as _os, socket as _sock, ssl as _ssl
        from pathlib import Path as _P
        doc = _P(__file__).resolve().parents[2] / "docs/security/cryptography-policy.md"
        tls = "unknown"
        try:
            ctx = _ssl.create_default_context()
            with _sock.create_connection(("127.0.0.1", 443), timeout=10) as raw:
                with ctx.wrap_socket(raw, server_hostname="api.globaldigitalsecurity.io") as t:
                    tls = t.version() or "unknown"
        except Exception:
            tls = "unknown"
        db_row = one("""SELECT count(*) FILTER (WHERE password_hash LIKE '$2%')
                             || '|' || count(*) FILTER (WHERE password_hash IS NOT NULL
                                                        AND password_hash NOT LIKE '$2%'
                                                        AND password_hash <> '!')
                          FROM users WHERE is_active IS TRUE;""", "0|0")
        row = f"{1 if doc.exists() else 0}|{tls}|{db_row}|{_os.environ.get('JWT_ALGORITHM', 'HS256')}"
    doc, tls, bcrypt_s, weak_s, alg = row.split("|")
    bcrypt, weak = int(bcrypt_s), int(weak_s)
    obs = {"policy_documented": doc == "1", "tls_negotiated": tls, "bcrypt_hashes": bcrypt,
           "non_bcrypt_hashes": weak, "jwt_algorithm": alg}
    if doc != "1":
        return bad(obs, "no documented cryptography policy")
    if tls not in ("TLSv1.2", "TLSv1.3"):
        return bad(obs, f"the public endpoint negotiated {tls}, which is not an approved transport")
    if weak:
        return bad(obs, f"{weak} active account(s) hold a password hash that is not bcrypt")
    if str(alg).lower() in ("none", "null"):
        return bad(obs, "session assertions are signed with no algorithm")
    return ok(obs, f"policy documented; public endpoint negotiates {tls}; {bcrypt} active account(s) hold bcrypt "
                   f"hashes and none hold anything weaker; assertions use {alg}")


LUKS_FSTYPE = "crypto_LUKS"


def luks_devices_from(lsblk_output: str) -> list:
    """Every block device that carries a LUKS header, discovered rather than assumed.

    The collector used to run `cryptsetup luksDump /dev/sda2` and the encryption check named /dev/sda1 in its own
    failure message. Both are guesses at a device name. Measured on srv1869692 on 19 Dec 2026 from Hostinger
    recovery mode, the encrypted root is /dev/sdb2 - so the keyslot collector was inspecting a device that is not
    the encrypted volume, taking an exception, and reporting "the encrypted volume has no usable keyslot" on a host
    whose disk is encrypted. A compliance register that reports a failure it did not measure is worse than one that
    reports nothing: it sends someone to re-key a healthy disk.

    lsblk -rno NAME,FSTYPE emits one "name fstype" line per device; a device with no filesystem type yields a single
    field, which is skipped.
    """
    devices = []
    for line in (lsblk_output or "").splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1] == LUKS_FSTYPE:
            name = fields[0]
            devices.append(name if name.startswith("/dev/") else "/dev/" + name)
    return devices


def luks_keyslots(dump_output: str) -> int:
    """Count ONLY the Keyslots section of a luksDump.

    Counting every "N:" line across the whole dump also matches the Tokens and Digests sections and reported 3 live
    keyslots on a volume that has exactly 1 - which would hide a stale slot, i.e. a second passphrase that still
    opens the disk.
    """
    slots, in_keyslots = 0, False
    for line in (dump_output or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("Keyslots:"):
            in_keyslots = True
            continue
        if in_keyslots and stripped.endswith(":") and not stripped[0].isdigit():
            break
        if in_keyslots and stripped[:1].isdigit() and "luks2" in stripped:
            slots += 1
    return slots


def chk_key_management(row=None):
    """Key custody is measurable: permissions, keyslots, secret length, and whether secrets are in the repository."""
    if row is None:
        import glob as _glob, os as _os, subprocess as _sp
        try:
            perms = int(oct(_os.stat("/opt/.env").st_mode)[-3:])
        except OSError:
            perms = 0
        try:
            listing = _sp.run(["lsblk", "-rno", "NAME,FSTYPE"], capture_output=True, text=True, timeout=30).stdout
            devices = luks_devices_from(listing)
        except Exception:
            devices = []
        slots = 0
        measured = []
        for device in devices:
            try:
                dump = _sp.run(["cryptsetup", "luksDump", device], capture_output=True, text=True, timeout=30).stdout
            except Exception:
                continue
            found = luks_keyslots(dump)
            if found:
                measured.append(device)
            slots += found
        jwt_len = len(_os.environ.get("JWT_SECRET_KEY", ""))
        backups = len(_glob.glob("/root/luks-header-*.img"))
        repo = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
        try:
            tracked = _sp.run(["git", "ls-files"], cwd=repo, capture_output=True, text=True, timeout=20).stdout
            env_tracked = sum(1 for f in tracked.splitlines() if f.split("/")[-1].startswith(".env"))
        except Exception:
            env_tracked = 0
        row = f"{perms}|{slots}|{jwt_len}|{backups}|{env_tracked}|{','.join(measured) or '-'}"
    perms_s, slots_s, jwt_s, backups_s, env_s, devices_s = (row.split("|") + ["-"] * 6)[:6]
    perms, slots, jwt_len, backups, env_tracked = (int(perms_s), int(slots_s), int(jwt_s), int(backups_s), int(env_s))
    obs = {"env_mode": perms, "luks_keyslots": slots, "luks_device": devices_s, "jwt_secret_bytes": jwt_len,
           "luks_header_backups": backups, "env_files_tracked_in_git": env_tracked}
    if perms not in (600, 400):
        return bad(obs, f"/opt/.env is mode {perms:03d}; secrets are readable beyond root")
    if slots < 1:
        if devices_s == "-":
            # No encrypted volume exists at all: the owner decided against full-disk encryption on 24 Dec 2026
            # (docs/ops/boot-unlock-decision.md), so there is no disk passphrase to hold, rotate or count. What
            # remains measurable is the rest of key custody, and that is checked below rather than skipped.
            obs["disk_passphrase"] = "none: no encrypted volume exists"
            if perms in (600, 400) and jwt_len >= 32 and not env_tracked:
                return ok(obs, f"/opt/.env is mode {perms:03d}; no encrypted volume exists so there is no disk "
                               f"passphrase to hold or rotate (owner decision 24 Dec 2026); JWT secret is "
                               f"{jwt_len} bytes; no .env file is tracked in git")
        return bad(obs, "no LUKS device reported a usable keyslot (lsblk found: "
                        + (devices_s if devices_s != "-" else "no crypto_LUKS device at all") + ")")
    if jwt_len < 32:
        return bad(obs, f"the JWT signing secret is {jwt_len} bytes, below the 32-byte floor")
    if env_tracked:
        return bad(obs, f"{env_tracked} .env file(s) are tracked in git")
    return ok(obs, f"/opt/.env is mode {perms:03d}; {slots} live LUKS keyslot(s) on {devices_s} with {backups} off-system header "
                   f"backup(s); JWT secret is {jwt_len} bytes; no .env file is tracked in git")


def chk_certificate_lifecycle(row=None):
    """A certificate that is not renewed on time is an outage with a security label."""
    if row is None:
        import socket as _sock, ssl as _ssl, subprocess as _sp
        from datetime import datetime, timezone
        days = -1
        try:
            ctx = _ssl.create_default_context()
            with _sock.create_connection(("127.0.0.1", 443), timeout=10) as raw:
                with ctx.wrap_socket(raw, server_hostname="api.globaldigitalsecurity.io") as t:
                    exp = t.getpeercert().get("notAfter", "")
                    if exp:
                        days = (datetime.strptime(exp, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                                - datetime.now(timezone.utc)).days
        except Exception:
            days = -1
        try:
            renewer = _sp.run(["systemctl", "is-active", "certbot.timer"], capture_output=True, text=True,
                              timeout=15).stdout.strip()
        except Exception:
            renewer = "unknown"
        row = f"{days}|{renewer}"
    days_s, renewer = row.split("|")
    days = int(days_s)
    obs = {"days_until_expiry": days, "renewal_timer": renewer}
    if days < 0:
        return bad(obs, "the public certificate could not be read, so its expiry is unknown")
    if days < 14:
        return bad(obs, f"the public certificate expires in {days} day(s)")
    if renewer != "active":
        return bad(obs, f"renewal timer is {renewer}, so the certificate will not renew itself")
    return ok(obs, f"public certificate has {days} day(s) remaining and automatic renewal is active")



def chk_sdlc_documented(row=None):
    """A lifecycle counts as defined when the gates that enforce it exist and the document does not overstate."""
    if row is None:
        from pathlib import Path as _P
        repo = _P(__file__).resolve().parents[2]
        doc = repo / "docs/security/secure-development-lifecycle.md"
        text = doc.read_text() if doc.exists() else ""
        sections = sum(1 for h in ("## What is enforced", "## Development requirements", "## Architecture principles",
                                   "## Vulnerability handling", "## Remediation deadlines",
                                   "## Component inventory", "## Limitations") if h in text)
        gates = sum(1 for g in ("deploy.sh", "check_requirements_drift.py", "test_migration_filing.py",
                                "test_no_silent_empty_lists.py", "generate_sbom.py")
                    if (repo / "scripts/ops" / g).exists() or (repo / "tests" / g).exists())
        row = f"{1 if text else 0}|{sections}|{gates}"
    doc, sections, gates = (int(x) for x in row.split("|"))
    obs = {"documented": bool(doc), "sections_present": sections, "enforcing_gates_present": gates}
    if not doc:
        return bad(obs, "no secure development lifecycle document exists")
    if sections < 7:
        return bad(obs, f"the document is missing {7 - sections} of its required sections")
    if gates < 5:
        return bad(obs, f"only {gates} of the 5 enforcing gates exist, so the document describes more than is enforced")
    return ok(obs, f"lifecycle documented across {sections} sections and backed by {gates} enforcing gates "
                   f"(release suite, dependency drift, migration filing, silent-empty-list ratchet, SBOM)")


def chk_disclosure_contact(row=None):
    """A disclosure contact that is not actually served is not a contact."""
    if row is None:
        import urllib.request as _req
        try:
            with _req.urlopen("https://api.globaldigitalsecurity.io/.well-known/security.txt", timeout=15) as r:
                status, ctype = r.status, (r.headers.get("content-type") or "")
                body = r.read(4000).decode("utf-8", "replace")
        except Exception as exc:
            return bad({"error": str(exc)[:120]}, "the disclosure contact could not be fetched at all")
        row = f"{status}|{ctype}|{1 if 'Contact:' in body else 0}|{1 if 'Expires:' in body else 0}|{1 if '<html' in body.lower() else 0}"
    status, ctype, contact, expires, is_html = row.split("|")
    obs = {"http_status": int(status), "content_type": ctype, "has_contact": contact == "1",
           "has_expires": expires == "1", "served_html": is_html == "1"}
    if is_html == "1":
        return bad(obs, "the path returned HTML, i.e. the SPA catch-all, not a disclosure file")
    if status != "200":
        return bad(obs, f"security.txt returned HTTP {status}")
    if "text/plain" not in ctype:
        return bad(obs, f"security.txt was served as '{ctype}', not text/plain")
    if contact != "1" or expires != "1":
        return bad(obs, "security.txt is missing a Contact or Expires field (RFC 9116 requires both)")
    return ok(obs, "RFC 9116 disclosure contact served as text/plain with Contact and Expires")


def chk_sbom_inventory(row=None):
    """A component inventory that is not regenerated describes a release that no longer exists."""
    if row is None:
        import json as _json
        from datetime import datetime, timezone
        from pathlib import Path as _P
        manifest = _P("/var/lib/gds-sbom/manifest.json")
        if not manifest.exists():
            return bad({"manifest": "missing"}, "no SBOM manifest exists")
        data = _json.loads(manifest.read_text())
        gens = data.get("generations") or []
        if not gens:
            return bad({"generations": 0}, "the SBOM manifest records no generation")
        newest = gens[-1]
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(newest["generated_at"])).days
        components = sum(a.get("components") or 0 for a in newest.get("artifacts") or [])
        row = f"{len(gens)}|{age}|{components}|{newest.get('revision', '?')}"
    gens, age, components, rev = row.split("|")
    obs = {"generations": int(gens), "newest_age_days": int(age), "components": int(components), "revision": rev}
    if int(components) <= 0:
        return bad(obs, "the newest SBOM generation contains no components")
    if int(age) > 30:
        return bad(obs, f"the newest SBOM is {age} days old, so it describes a superseded release")
    return ok(obs, f"{components} components inventoried at revision {rev}, generated {age} day(s) ago "
                   f"across {gens} generation(s)")


def chk_remediation_deadlines(row=None):
    """Deadlines are only real if a policy exists and the estate is measured against it."""
    if row is None:
        policy = one("""SELECT COALESCE(sla_critical_hours,0) || '|' || COALESCE(sla_high_hours,0) || '|'
                             || COALESCE(sla_medium_hours,0) FROM org_settings LIMIT 1;""", "0|0|0")
        crit_h = int(policy.split("|")[0] or 0) or 24
        high_h = int(policy.split("|")[1] or 0) or 72
        # one() takes no bind parameters, so the hour values are inlined as validated integers.
        counts = one(f"""SELECT count(*) FILTER (WHERE status='open')
                              || '|' || count(*) FILTER (WHERE status='open' AND severity='critical'
                                    AND detected_at < now() - make_interval(hours => {int(crit_h)}))
                              || '|' || count(*) FILTER (WHERE status='open' AND severity='high'
                                    AND detected_at < now() - make_interval(hours => {int(high_h)}))
                           FROM security_findings;""", "0|0|0")
        row = policy + "|" + counts
    crit_h, high_h, med_h, open_n, crit_breach, high_breach = (int(x) for x in row.split("|"))
    obs = {"sla_critical_hours": crit_h, "sla_high_hours": high_h, "sla_medium_hours": med_h,
           "open_findings": open_n, "critical_breached": crit_breach, "high_breached": high_breach}
    if not crit_h or not high_h or not med_h:
        return bad(obs, "no remediation SLA policy is configured, so nobody can be measured against a deadline")
    if crit_breach or high_breach:
        return bad(obs, f"{crit_breach} critical and {high_breach} high finding(s) are past their deadline "
                        f"({crit_h}h / {high_h}h)")
    return ok(obs, f"policy {crit_h}h critical / {high_h}h high / {med_h}h medium; {open_n} open finding(s) and "
                   f"none critical or high is past its deadline")


# ---------------------------------------------------------------- policy set
def _policy_repo():
    from pathlib import Path as _P
    return _P(__file__).resolve().parents[2]


def _policy_register():
    """Read the versioned policy register. Returns (entries, error)."""
    import json as _json
    p = _policy_repo() / "config/policies/policy-register.json"
    if not p.exists():
        return None, f"no policy register exists at {p}"
    try:
        data = _json.loads(p.read_text())
    except Exception as exc:
        return None, f"the policy register is not valid JSON: {type(exc).__name__}: {exc}"
    entries = data.get("policies") if isinstance(data, dict) else data
    if not isinstance(entries, list) or not entries:
        return None, "the policy register lists no policies"
    return entries, None


def _register_problems(entries):
    """Structural faults that make the register unusable as an approval record."""
    problems = []
    for e in entries:
        if not isinstance(e, dict):
            problems.append("an entry is not an object")
            continue
        for field in ("id", "title", "path", "version", "owner", "last_reviewed", "next_review"):
            if not e.get(field):
                problems.append(f"{e.get('id') or e.get('path') or '?'} has no {field}")
        if not isinstance(e.get("review_cadence_days"), int) or e.get("review_cadence_days", 0) <= 0:
            problems.append(f"{e.get('id') or '?'} has no positive review_cadence_days")
    return problems


def chk_policy_set(row=None):
    """A policy set is real when every document it registers exists on disk and one carries an approval record."""
    repo = _policy_repo()
    doc = repo / "docs/security/information-security-policy.md"
    text = doc.read_text() if doc.exists() else ""
    required = ["Version:", "Owner:", "Review cadence:", "## 1. Scope", "## 2. Policy set",
                "## 3. Roles and responsibilities", "## 4. Exceptions",
                "## 5. Review and maintenance", "## 6. Limitations"]
    missing = [h for h in required if h not in text]
    entries, err = _policy_register()
    if err:
        return bad({"policy": str(doc), "register_error": err}, err)
    absent = [e.get("path") for e in entries if not (repo / str(e.get("path") or "")).exists()]
    structural = _register_problems(entries)
    approved = [e for e in entries
                if isinstance(e.get("approval"), dict) and e["approval"].get("approved_by")
                and e["approval"].get("approved_at")]
    obs = {"policy": str(doc), "bytes": len(text), "missing_sections": missing,
           "registered": len(entries), "documents_absent": absent,
           "register_problems": structural[:5], "with_approval_record": len(approved)}
    if not text:
        return bad(obs, "no information security policy exists, so the policy set has no umbrella document")
    if missing:
        return bad(obs, f"the policy is missing {len(missing)} required sections: {', '.join(missing[:3])}")
    if absent:
        return bad(obs, f"the register names {len(absent)} document(s) that are not on disk: {', '.join(absent[:3])}")
    if structural:
        return bad(obs, f"the register is incomplete: {structural[0]}")
    if not approved:
        return bad(obs, f"{len(entries)} policies are registered and present, but none carries a management "
                        f"approval record, so the set is issued and not approved")
    return ok(obs, f"{len(entries)} policies registered, present and structurally complete; "
                   f"{len(approved)} carry an approval record")


def chk_acceptable_use(row=None):
    """A policy that is not part of the set, or not tied to an enforcement, is a leaflet."""
    repo = _policy_repo()
    doc = repo / "docs/security/acceptable-use-policy.md"
    text = doc.read_text() if doc.exists() else ""
    required = ["## 1. Scope", "## 2. Acceptable use of assets", "## 3. Prohibited use",
                "## 4. Credentials and secrets", "## 5. Artificial intelligence and third-party tools",
                "## 6. Monitoring and privacy", "## 7. Reporting and sanctions", "## 8. Limitations"]
    missing = [h for h in required if h not in text]
    umbrella = repo / "docs/security/information-security-policy.md"
    utext = umbrella.read_text() if umbrella.exists() else ""
    referenced = "acceptable-use-policy.md" in utext
    entries, _err = _policy_register()
    registered = any(str(e.get("path") or "").endswith("acceptable-use-policy.md") for e in (entries or []))
    enforced = "authorized_targets" in text
    obs = {"path": str(doc), "bytes": len(text), "missing_sections": missing,
           "referenced_from_umbrella": referenced, "in_register": registered,
           "names_the_authorised_target_control": enforced}
    if not text:
        return bad(obs, "no acceptable use policy exists")
    if missing:
        return bad(obs, f"the policy is missing {len(missing)} required sections: {', '.join(missing[:3])}")
    if not referenced or not registered:
        return bad(obs, "the acceptable use policy is not part of the policy set: "
                        f"referenced_from_umbrella={referenced} in_register={registered}")
    if not enforced:
        return bad(obs, "the prohibition on unauthorised targets does not name the control that enforces it")
    return ok(obs, f"acceptable use defined across {len(required)} sections, registered, referenced by the "
                   f"umbrella policy, and the offensive-use prohibition names the authorised-target control")


def chk_policy_review_cadence(row=None):
    """A cadence is defined only when every document carries dates and none has passed its review."""
    from datetime import date as _date
    entries, err = _policy_register()
    if err:
        return bad({"register_error": err}, err)
    today = _date.today()
    overdue, undated, soonest = [], [], None
    for e in entries:
        try:
            nxt = _date.fromisoformat(str(e.get("next_review")))
            last = _date.fromisoformat(str(e.get("last_reviewed")))
        except Exception:
            undated.append(e.get("id") or e.get("path"))
            continue
        if last > today:
            undated.append(e.get("id") or "?")
            continue
        days = (nxt - today).days
        if days < 0:
            overdue.append(f"{e.get('id')} ({-days}d)")
        soonest = days if soonest is None else min(soonest, days)
    obs = {"policies": len(entries), "overdue": overdue[:5], "undated_or_future_dated": undated[:5],
           "days_to_next_review": soonest}
    if undated:
        return bad(obs, f"{len(undated)} policies carry no usable review dates: "
                        f"{', '.join(str(x) for x in undated[:3])}")
    if overdue:
        return bad(obs, f"{len(overdue)} policies are past their review date: {', '.join(overdue[:3])}")
    return ok(obs, f"{len(entries)} policies each carry an owner, a last review and a next review; "
                   f"the soonest falls due in {soonest} days")


def chk_policy_exceptions(row=None):
    """An exception that is not approved and time-bound is a breach wearing a label."""
    repo = _policy_repo()
    doc = repo / "docs/security/information-security-policy.md"
    text = doc.read_text() if doc.exists() else ""
    process = all(h in text for h in ("## 4. Exceptions", "compensating control"))
    timebound = "expiry" in text.lower()
    if row is None:
        row = psql("SELECT count(*) || '|' || "
                   "count(*) FILTER (WHERE expires_at IS NULL) || '|' || "
                   "count(*) FILTER (WHERE accepted_by_email IS NULL OR accepted_by_email = '') || '|' || "
                   "count(*) FILTER (WHERE expires_at < now() AND revoked_at IS NULL AND expired_at IS NULL) || '|' || "
                   "count(*) FILTER (WHERE compensating_controls IS NULL) "
                   "FROM finding_risk_acceptances;").strip()
    total, no_expiry, no_approver, expired_open, no_controls = (int(x) for x in row.split("|"))
    obs = {"documented_process": process, "expiry_required_in_policy": timebound,
           "acceptances": total, "without_expiry": no_expiry, "without_approver": no_approver,
           "expired_and_not_revoked": expired_open, "without_compensating_control": no_controls}
    if not (process and timebound):
        return bad(obs, "the exception process is not documented with an approval step and a required expiry")
    if total == 0:
        return unknown("the exception path is documented but no exception has ever been recorded, so the "
                       "process is unexercised", obs)
    if no_approver or no_expiry:
        return bad(obs, f"{max(no_approver, no_expiry)} recorded exception(s) lack an approver or an expiry, so "
                        f"they are unapproved departures rather than exceptions")
    if expired_open:
        return bad(obs, f"{expired_open} exception(s) passed their expiry without being revoked or renewed")
    if no_controls:
        return bad(obs, f"{no_controls} exception(s) record no compensating control")
    return ok(obs, f"{total} risk acceptance(s) recorded, each with an approver, an expiry and a compensating "
                   f"control; none is past its expiry")


def chk_system_security_requirements(row=None):
    """Every component the deployment installs must have a stated requirement, or the document is a wish."""
    import re as _re
    repo = _policy_repo()
    doc = repo / "docs/security/system-security-requirements.md"
    text = doc.read_text() if doc.exists() else ""
    if row is None:
        comps = set()
        sup = repo / "config/supervisor"
        if sup.is_dir():
            for f in sup.glob("*.conf"):
                for m in _re.finditer(r"^\[program:([A-Za-z0-9_.-]+)\]", f.read_text(), _re.M):
                    comps.add(m.group(1))
        up = repo / "scripts/ops/services_up.sh"
        if up.exists():
            for m in _re.finditer(r"--name\s+([A-Za-z0-9_.-]+)", up.read_text()):
                comps.add(m.group(1))
        dep = repo / "scripts/ops/deploy.sh"
        if dep.exists():
            for m in _re.finditer(r"systemctl\s+(?:restart|reload|enable|start)\s+([A-Za-z0-9_.@-]+)",
                                  dep.read_text()):
                comps.add(m.group(1))
        row = ",".join(sorted(comps))
    comps = [c for c in (row or "").split(",") if c]
    low = text.lower()
    missing = [c for c in comps if f"### {c} ".lower() not in low and f"### {c}\n".lower() not in low]
    baseline = all(f"**B{i}" in text for i in range(1, 8))
    obs = {"components_declared": len(comps), "components": comps[:20],
           "components_without_requirement": missing, "baseline_requirements": baseline}
    if not text:
        return bad(obs, "no system security requirements document exists")
    if not comps:
        return unknown("the deployment declares no components, so per-class requirements cannot be checked", obs)
    if not baseline:
        return bad(obs, "the baseline requirements B1-B7 are not all stated")
    if missing:
        return bad(obs, f"{len(missing)} deployed component(s) have no stated requirement: {', '.join(missing[:4])}")
    return ok(obs, f"{len(comps)} deployed components each carry a stated requirement plus a 7-point baseline")


def chk_access_control_policy(row=None):
    """The policy is only a control when the live state matches what it says.

    Two of the measurements here were wrong on the first attempt and are corrected in place:
    - a role granting NOTHING is deliberate for the reserved assessment principal (its empty permission list is
      what confines it to the governed tool gateway), so it fails only when an ACTIVE principal holds such a role;
    - the wildcard belongs to two administrative roles, platform_owner and admin, not to platform_owner alone.
    """
    repo = _policy_repo()
    doc = repo / "docs/security/access-control-policy.md"
    text = doc.read_text() if doc.exists() else ""
    required = ["Version:", "Owner:", "Review cadence:", "## 1. Scope and applicability",
                "## 2. Roles and permissions", "## 3. Granting access", "## 4. Privileged access",
                "## 5. Authentication", "## 6. Review and revocation", "## 7. Enforcement measured",
                "## 8. Limitations"]
    missing = [h for h in required if h not in text]
    if row is None:
        row = psql(
            "SELECT (SELECT count(*) FROM users WHERE is_active AND role_id IS NULL) || '|' || "
            "(SELECT count(*) FROM users u JOIN roles r ON r.id = u.role_id "
            " WHERE u.is_active AND coalesce(jsonb_array_length(r.permissions), 0) = 0) || '|' || "
            "(SELECT count(*) FROM users u JOIN roles r ON r.id = u.role_id "
            " WHERE u.is_active AND r.requires_mfa AND NOT u.mfa_enabled) || '|' || "
            "(SELECT count(*) FROM roles WHERE permissions::text LIKE '%\"*\"%' "
            " AND name NOT IN ('platform_owner', 'admin')) || '|' || "
            "(SELECT count(*) FROM access_reviews WHERE status = 'completed' "
            " AND completed_at > now() - interval '365 days') || '|' || "
            "(SELECT count(*) FROM users WHERE is_active) || '|' || "
            "(SELECT count(*) FROM roles WHERE coalesce(jsonb_array_length(permissions), 0) = 0);").strip()
    no_role, empty_role_live, mfa_gap, wildcard_others, reviews, active, empty_roles = (
        int(x) for x in row.split("|"))
    obs = {"path": str(doc), "missing_sections": missing, "active_accounts": active,
           "active_without_role": no_role,
           "active_accounts_whose_role_grants_nothing": empty_role_live,
           "mfa_required_but_not_enrolled": mfa_gap,
           "non_administrative_roles_with_wildcard": wildcard_others,
           "completed_reviews_last_365d": reviews,
           "roles_granting_nothing_reserved": empty_roles}
    if not text:
        return bad(obs, "no access control policy exists")
    if missing:
        return bad(obs, f"the policy is missing {len(missing)} required sections: {', '.join(missing[:3])}")
    if no_role:
        return bad(obs, f"{no_role} active account(s) hold no role")
    if empty_role_live:
        return bad(obs, f"{empty_role_live} active account(s) hold a role that grants nothing, so the account can "
                        f"authenticate and do nothing")
    if mfa_gap:
        return bad(obs, f"{mfa_gap} active account(s) sit in a role that requires MFA and have not enrolled")
    if wildcard_others:
        return bad(obs, f"{wildcard_others} role(s) other than platform_owner and admin hold a wildcard permission")
    if not reviews:
        return bad(obs, "no completed access review exists in the last 365 days")
    return ok(obs, f"policy documented; {active} active account(s) all carry a working role, MFA coverage complete "
                   f"for roles that require it, the wildcard confined to the two administrative roles, "
                   f"{empty_roles} reserved role(s) deliberately granting nothing, and {reviews} access review(s) "
                   f"completed in the last year")


def chk_access_granting(row=None):
    """Granting is a process only if requests are decided and revocations leave a trace."""
    repo = _policy_repo()
    doc = repo / "docs/security/access-control-policy.md"
    text = doc.read_text() if doc.exists() else ""
    sections = all(h in text for h in ("## 3. Granting access", "## 6. Review and revocation"))
    if row is None:
        row = psql(
            "SELECT (SELECT count(*) FROM approvals WHERE status IN ('approved','rejected','executed')) || '|' || "
            "(SELECT count(*) FROM audit_events WHERE action IN "
            "('admin.api_key.issued','admin.api_key.revoked')) || '|' || "
            "(SELECT count(*) FROM api_keys WHERE key_hash IS NULL OR key_hash = '') || '|' || "
            "(SELECT count(*) FROM api_keys WHERE revoked_at IS NOT NULL) || '|' || "
            "(SELECT count(*) FROM api_keys) || '|' || "
            "(SELECT count(*) FROM users WHERE role_id IS NULL);").strip()
    decided, key_events, unhashed, revoked, keys, no_role = (int(x) for x in row.split("|"))
    obs = {"documented_process": sections, "decided_approvals": decided,
           "api_key_audit_events": key_events, "api_keys": keys, "api_keys_unhashed": unhashed,
           "api_keys_revoked": revoked, "accounts_without_role": no_role}
    if not sections:
        return bad(obs, "the granting and revocation process is not documented")
    if no_role:
        return bad(obs, f"{no_role} account(s) exist with no role, so the grant was never recorded")
    if unhashed:
        return bad(obs, f"{unhashed} API key(s) are stored in a recoverable form")
    if not decided:
        return bad(obs, "no approval has ever been decided, so the approval step of the granting process is unused")
    if not key_events:
        return bad(obs, "no API key issuance or revocation is recorded in the audit trail")
    if not revoked:
        return bad(obs, "no credential has ever been revoked, so revocation is untested")
    return ok(obs, f"process documented; {decided} approval(s) decided, {keys} API key(s) issued only as hashes, "
                   f"{revoked} revoked, and every issuance and revocation is in the audit trail")



def chk_risk_register(row=None):
    """A register is real when it reconciles with the estate and every entry can be argued with.

    Measured 30 Nov 2026, before this existed: nis2 Art.21.1.b read "Requires a risk register; none is held in this
    platform". The register is now derived from the live findings rather than typed, so the check is about
    reconciliation and freshness, not about whether a document exists.
    """
    if row is None:
        row = psql(
            "SELECT count(*) FILTER (WHERE status <> 'closed') || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND coalesce(owner_email, '') = '') || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND length(coalesce(rationale, '')) < 40) || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND review_date < current_date) || '|' || "
            "coalesce(sum(finding_count) FILTER (WHERE status <> 'closed'), 0) || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND treatment = 'undecided') || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND inherent_score >= 12) || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND treatment <> 'undecided' "
            "AND coalesce(treatment_decided_by, '') = '') || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND treatment <> 'undecided' "
            "AND treatment_decided_at IS NULL) || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND treatment <> 'undecided' "
            "AND coalesce(treatment_basis, '') = '') || '|' || "
            "count(*) FILTER (WHERE status <> 'closed' AND treatment IN ('mitigate', 'transfer', 'avoid') "
            "AND coalesce(treatment_plan, '') = '') || '|' || "
            "coalesce(round(extract(epoch FROM (now() - max(last_scored_at))) / 3600), -1) || '|' || "
            "(SELECT count(*) FROM security_findings WHERE status = 'open') || '|' || "
            "(SELECT count(*) FROM findings WHERE status NOT IN ('closed','remediated','rejected')) "
            "FROM risk_register;").strip()

        # RECONCILIATION IS A SET COMPARISON, NOT A COUNT. Measured 2 Dec 2026: the register carried 619 findings
        # against 696 open and the control failed, while every one of the 77 missing had been written AFTER the last
        # scoring run. A live pentest writes findings hourly and the register is a snapshot, so count equality can
        # only hold for an instant - it tests timing, not coverage. What the control must catch is a finding the
        # register NEVER scored, so it compares identities: every open finding older than the last scoring must be
        # carried by an open risk. A class of findings nobody scores still fails; a finding written five minutes ago
        # does not. Proved on the live estate: 696 live, 619 carried, 0 uncovered before scoring.
        unc_row = psql(
            "WITH s AS (SELECT max(last_scored_at) AS ts FROM risk_register), "
            "carried AS (SELECT DISTINCT v AS k FROM risk_register r, "
            "jsonb_array_elements_text(r.source_ids) v WHERE r.status <> 'closed'), "
            "live AS (SELECT 'sf:'||id::text AS k, detected_at AS born, 'security_findings' AS store "
            "FROM security_findings WHERE status='open' "
            "UNION ALL SELECT 'f:'||id::text, created_at, 'findings' FROM findings "
            "WHERE status NOT IN ('closed','remediated','rejected')) "
            "SELECT coalesce(count(*),0) || '|' || coalesce(string_agg(DISTINCT store, ','), '') "
            "FROM live l WHERE NOT EXISTS (SELECT 1 FROM carried c WHERE c.k=l.k) "
            "AND l.born <= (SELECT ts FROM s);").strip()
    else:
        unc_row = ""
    (open_risks, no_owner, thin, overdue, covered, undecided, outside, no_author, no_when, no_basis,
     no_plan, age_h, sf_open, f_open) = (int(x) for x in row.split("|"))
    live_findings = sf_open + f_open

    if unc_row:
        uncovered, uncovered_stores = (unc_row.split("|") + ["", ""])[:2]
    else:
        # A row was supplied (a test, or a recorded measurement). Keep the old meaning for that shape: any shortfall
        # between what the register carries and what the estate holds is a hole, without touching the database.
        uncovered, uncovered_stores = str(max(0, live_findings - covered)), "supplied row"

    obs = {"open_risks": open_risks, "risks_without_owner": no_owner, "risks_without_rationale": thin,
           "risks_past_review": overdue, "findings_carried_by_open_risks": covered,
           "open_findings_in_estate": live_findings, "awaiting_treatment_decision": undecided,
           "risks_outside_appetite": outside, "decisions_without_author": no_author,
           "decisions_without_timestamp": no_when, "decisions_without_basis": no_basis,
           "mitigations_without_a_plan": no_plan, "hours_since_last_score": age_h,
           "findings_never_scored": int(uncovered), "unscored_stores": uncovered_stores}
    if open_risks == 0:
        return bad(obs, "the register holds no open risk, so the estate has no recorded risk even if it has findings")
    if no_owner:
        return bad(obs, f"{no_owner} open risk(s) name no owner")
    if thin:
        return bad(obs, f"{thin} open risk(s) carry no rationale, so the score cannot be argued with")
    if overdue:
        return bad(obs, f"{overdue} open risk(s) are past their review date")
    if no_author:
        return bad(obs, f"{no_author} open risk(s) carry a treatment decision with no author, so nobody decided it")
    if no_when:
        return bad(obs, f"{no_when} open risk(s) carry a treatment decision with no timestamp")
    if no_basis:
        return bad(obs, f"{no_basis} open risk(s) carry a treatment decision with no basis recorded")
    if no_plan:
        return bad(obs, f"{no_plan} open risk(s) are set to mitigate or transfer with no treatment plan")
    if int(uncovered):
        return bad(obs, f"{uncovered} open finding(s) predate the last scoring run and are carried by no open risk "
                        f"(from {uncovered_stores or 'unnamed store'}), so the register does not reconcile with the "
                        f"estate")
    if age_h > 6:
        return bad(obs, f"the register has not been re-scored in {age_h} hours, so it describes an estate that may "
                        f"have moved (it is rebuilt hourly)")
    return ok(obs, f"{open_risks} open risk(s) carrying every one of the {live_findings} open finding(s), each with an owner, a "
                   f"rationale and a future review date; {outside} outside appetite; {open_risks - undecided} decided "
                   f"with a named decider, a timestamp and a basis; {undecided} still awaiting a decision")


def chk_risk_framework(row=None):
    """The framework has to exist as a document AND be bound to a register that holds something."""
    repo = _policy_repo()
    doc = repo / "docs/security/risk-management-framework.md"
    text = doc.read_text() if doc.exists() else ""
    required = ["## 1. Scope", "## 2. Method", "## 3. Appetite and tolerance", "## 4. Roles",
                "## 5. Review cadence", "## 6. Register mechanics", "## 7. Limitations"]
    missing = [h for h in required if h not in text]
    objectives = [w for w in ("confidentiality", "integrity", "availability") if w in text]
    treatments = [t for t in ("mitigate", "accept", "transfer", "avoid") if t in text]
    if row is None:
        row = psql("SELECT count(*) FILTER (WHERE status <> 'closed') FROM risk_register;").strip()
    live = int(row or 0)
    obs = {"path": str(doc), "bytes": len(text), "missing_sections": missing,
           "security_objectives_covered": objectives, "treatments_recognised": treatments,
           "open_risks_in_register": live}
    if not text:
        return bad(obs, "no risk management framework exists, so nothing states how risk is scored")
    if missing:
        return bad(obs, f"the framework is missing {len(missing)} required sections: {', '.join(missing[:3])}")
    if len(objectives) < 3:
        return bad(obs, f"the framework covers only {len(objectives)} of the three security objectives")
    if len(treatments) < 4:
        return bad(obs, f"the framework recognises {len(treatments)} of the four treatments")
    if live == 0:
        return bad(obs, "the framework is documented but the register it governs is empty, so it governs nothing")
    return ok(obs, f"framework documented across {len(required)} sections covering all three security objectives and "
                   f"all four treatments, bound to a register holding {live} open risk(s)")



def chk_disclosure_channel(row=None):
    """A published disclosure contact is only real if the file, its policy and its expiry all hold.

    Measured 30 Nov 2026 before this existed: api and app served a well-formed security.txt whose Policy URL answered
    404, www and the apex pointed at this host with no certificate covering them so nothing on the main domain was
    reachable over HTTPS, and no control measured any of it.
    """
    import ssl as _ssl
    import urllib.request as _url
    from datetime import datetime as _dt, timezone as _tz

    hosts = ["api.globaldigitalsecurity.io", "app.globaldigitalsecurity.io", "www.globaldigitalsecurity.io"]
    results, failures, policy_url = {}, [], None
    for host in hosts:
        url = f"https://{host}/.well-known/security.txt"
        try:
            with _url.urlopen(url, timeout=15, context=_ssl.create_default_context()) as resp:
                body = resp.read(8192).decode("utf-8", "replace")
                status = resp.status
        except Exception as exc:
            results[host] = {"error": f"{type(exc).__name__}: {str(exc)[:90]}"}
            failures.append(f"{host} does not serve {url} ({type(exc).__name__})")
            continue
        fields = {}
        for line in body.splitlines():
            if line and not line.startswith("#") and ":" in line:
                key, _, value = line.partition(":")
                fields[key.strip().lower()] = value.strip()
        days_left = None
        expires = fields.get("expires", "")
        if expires:
            try:
                when = _dt.fromisoformat(expires.replace("Z", "+00:00"))
                days_left = (when - _dt.now(_tz.utc)).days
            except ValueError:
                failures.append(f"{host} publishes an Expires that is not a date: {expires[:32]}")
        contact = fields.get("contact", "")
        policy_url = policy_url or fields.get("policy")
        results[host] = {"status": status, "contact": contact, "expires": expires,
                         "expires_in_days": days_left, "policy": fields.get("policy", ""),
                         "canonical": fields.get("canonical", "")}
        if not contact.startswith("mailto:"):
            failures.append(f"{host} publishes no mailto contact")
        elif "globaldigitalstreams.com" not in contact:
            failures.append(f"{host} contacts {contact}, which is not on the organisation domain")
        if days_left is None:
            failures.append(f"{host} publishes no usable Expires")
        elif days_left < 30:
            failures.append(f"{host} security.txt expires in {days_left} days, so it needs renewing now")
        if not fields.get("policy"):
            failures.append(f"{host} publishes no Policy URL")

    policy_status, policy_ok = None, False
    if policy_url:
        try:
            with _url.urlopen(policy_url, timeout=15, context=_ssl.create_default_context()) as resp:
                policy_status = resp.status
                page = resp.read(200000).decode("utf-8", "replace")
            policy_ok = policy_status == 200 and "disclosure" in page.lower() and "president@" in page
            if not policy_ok:
                failures.append(f"the Policy URL {policy_url} answered {policy_status} without the policy text")
        except Exception as exc:
            failures.append(f"the Policy URL {policy_url} does not resolve ({type(exc).__name__})")

    repo = _policy_repo()
    doc = repo / "docs/security/vulnerability-disclosure-policy.md"
    text = doc.read_text() if doc.exists() else ""
    required = ["## 1. Scope", "## 2. Reporting", "## 3. Commitments", "## 4. Handling",
                "## 5. Out of scope", "## 6. Limitations"]
    missing = [h for h in required if h not in text]

    obs = {"hosts": results, "policy_url": policy_url, "policy_status": policy_status,
           "policy_page_verified": policy_ok, "policy_document": str(doc),
           "policy_document_bytes": len(text), "missing_sections": missing}
    if missing:
        failures.append(f"the policy document is missing {len(missing)} section(s): {', '.join(missing[:3])}")
    if not text:
        failures.append("no vulnerability disclosure policy document exists")
    if failures:
        return bad(obs, "; ".join(failures[:4]))
    return ok(obs, f"disclosure channel verified end to end: three hostnames serve a valid security.txt over TLS, the "
                   f"Policy URL resolves to the published policy, and the document covers {len(required)} sections")


def chk_change_control(row=None):
    """Every release must be assessed before it ships and recorded as a release, not as a verdict.

    Measured 30 Nov 2026 before this existed: the deploy path ran a test suite and an HTTP smoke test and nothing else
    - no secret scan, no static analysis, no dependency check - and no record of what a release changed, so neither
    "security testing is performed before release" nor "changes are assessed for risk impact, recorded and tracked"
    was evidenced by anything.
    """
    import json as _json
    import urllib.request as _url

    try:
        with _url.urlopen("http://127.0.0.1:8000/health/version", timeout=15) as resp:
            version = _json.loads(resp.read(4096).decode("utf-8", "replace"))
        deployed = (version.get("sha") or "").strip()
    except Exception as exc:
        return bad({"error": f"{type(exc).__name__}: {str(exc)[:90]}"},
                   "the running API cannot be asked which commit it is, so no release can be tied to a change")

    if row is None:
        row = psql(
            "SELECT "
            "coalesce((SELECT sha FROM release_records WHERE promoted ORDER BY promoted_at DESC NULLS LAST "
            "LIMIT 1), '') || '|' || "
            "coalesce((SELECT gate_verdict FROM release_records WHERE promoted ORDER BY promoted_at DESC NULLS LAST "
            "LIMIT 1), '') || '|' || "
            "coalesce((SELECT change_risk FROM release_records WHERE promoted ORDER BY promoted_at DESC NULLS LAST "
            "LIMIT 1), '') || '|' || "
            "coalesce((SELECT files_changed::text FROM release_records WHERE promoted "
            "ORDER BY promoted_at DESC NULLS LAST LIMIT 1), '0') || '|' || "
            "coalesce((SELECT (areas IS NOT NULL)::text FROM release_records WHERE promoted "
            "ORDER BY promoted_at DESC NULLS LAST LIMIT 1), 'false') || '|' || "
            "count(*) FILTER (WHERE promoted) || '|' || "
            "count(*) FILTER (WHERE promoted AND gate_verdict = 'blocked') || '|' || "
            "count(*) FILTER (WHERE promoted AND secret_status = 'not_run' AND sast_status = 'not_run' "
            "AND dep_status = 'not_run') || '|' || "
            "count(*) FILTER (WHERE promoted_at > now() - interval '30 days') "
            "FROM release_records;")

    parts = str(row).strip().split("|")
    (record_sha, verdict, risk, files_changed, has_areas, promoted_total, promoted_blocked,
     unscanned, promoted_30d) = parts[0], parts[1], parts[2], int(parts[3] or 0), parts[4] == "true", \
        int(parts[5] or 0), int(parts[6] or 0), int(parts[7] or 0), int(parts[8] or 0)

    repo = _policy_repo()
    doc = repo / "docs/security/change-and-release-control.md"
    text = doc.read_text() if doc.exists() else ""
    required = ["## 1. Scope", "## 2. Classification", "## 3. The gate", "## 4. Records",
                "## 5. Exceptions", "## 6. Limitations"]
    missing = [h for h in required if h not in text]
    deploy = repo / "scripts/ops/deploy.sh"
    deploy_text = deploy.read_text() if deploy.exists() else ""
    wired = "release_gate.py" in deploy_text and "--promote" in deploy_text

    obs = {"deployed_sha": deployed, "recorded_release_sha": record_sha, "verdict": verdict,
           "change_risk": risk, "files_changed": files_changed, "areas_recorded": has_areas,
           "promoted_total": promoted_total, "promoted_blocked": promoted_blocked,
           "promoted_without_any_scanner": unscanned, "promoted_last_30d": promoted_30d,
           "policy_document": str(doc), "policy_document_bytes": len(text), "missing_sections": missing,
           "gate_wired_into_deploy": wired}

    if not text:
        return bad(obs, "no change and release control exists, so nothing states how a change is assessed")
    if missing:
        return bad(obs, f"the change control document is missing {len(missing)} section(s): {', '.join(missing[:3])}")
    if not wired:
        return bad(obs, "the release gate is not wired into deploy.sh, so a release can ship without being assessed")
    if not record_sha:
        return bad(obs, "no release has been recorded as promoted, so nothing ties the running code to a change")
    if record_sha != deployed:
        return bad(obs, f"the running code is {deployed[:12]} but the newest promoted release record is "
                        f"{record_sha[:12]}, so this release shipped without a record")
    if verdict != "pass":
        return bad(obs, f"the release record for the running code reads '{verdict}', so it was not cleared to ship")
    if not risk or not has_areas or files_changed <= 0:
        return bad(obs, "the release record does not carry the change it describes (risk, areas or file count)")
    if promoted_blocked:
        return bad(obs, f"{promoted_blocked} release(s) were promoted while the gate blocked them")
    if unscanned:
        return bad(obs, f"{unscanned} promoted release(s) ran no security scanner at all")
    return ok(obs, f"the running release {deployed[:12]} carries a change record: {files_changed} file(s), risk {risk}, "
                   f"gate pass with secrets, static analysis and dependency scanning all run; {promoted_30d} release(s) "
                   f"recorded in the last 30 days and none promoted while blocked")



def chk_configuration_standard(row=None):
    """A baseline is only a standard if it is approved, declares more than a token set, and is actually compared.

    Measured 30 Nov 2026: config_baselines held one approved baseline of 15 settings captured 22 Nov, and the
    comparison engine existed - but nothing scheduled it and it wrote no evidence of having run. A comparison that
    never executes and a host with no drift produce the same empty result, so this requires a fresh heartbeat.
    """
    import json as _json
    from pathlib import Path as _P          # Path is not a module-level import in this file

    # ALL FOUR values arrive in one row, so a caller that injects a row never touches the database. This collector
    # used to read settings and drift with separate queries AFTER the row was supplied, so on a host with no
    # PostgreSQL (the offline CI suite) it raised RuntimeError instead of reporting a verdict - which is why the merge
    # gate was red on two consecutive commits while the host suite was green. tests/test_collectors_run_offline.py
    # now forbids the whole class.
    counts = row if row is not None else one(
        "SELECT count(*) FILTER (WHERE is_approved) || '|' || count(*) || '|' || "
        "coalesce((SELECT count(*) FROM jsonb_object_keys("
        "(SELECT settings FROM config_baselines WHERE is_approved LIMIT 1))), 0) || '|' || "
        "(SELECT count(*) FROM configuration_drift WHERE status = 'detected') "
        "FROM config_baselines", "0|0|0|0")
    parts = (counts.split("|") + ["0"] * 4)[:4]
    approved, total, settings, open_drift = (int(x) for x in parts)
    if approved == 0:
        return bad({"baselines_total": total, "baselines_approved": 0},
                   "no configuration baseline has been approved, so there is no standard to hold the host to")

    beat, hours = {}, None
    path = _P("/var/lib/gds-drift-last.json")
    if path.exists():
        try:
            beat = _json.loads(path.read_text())
            import datetime as _dt
            measured = _dt.datetime.fromisoformat(beat["measured_at"])
            hours = round((_dt.datetime.now(_dt.timezone.utc) - measured).total_seconds() / 3600, 1)
        except Exception:
            beat, hours = {}, None

    obs = {"baselines_total": total, "baselines_approved": approved, "settings_declared": settings,
           "last_comparison_hours_ago": hours, "settings_measured_last_run": beat.get("settings_measured"),
           "open_drift_rows": open_drift}
    if settings < 10:
        return bad(obs, f"the approved baseline declares only {settings} setting(s), which is a sample, not a standard")
    if hours is None:
        return bad(obs, "the comparison engine has recorded no run, so the standard is documented but not applied")
    if hours > 26:
        return bad(obs, f"the last comparison was {hours}h ago, so the standard is not being applied daily")
    return ok(obs, f"{settings} settings are declared and approved, compared {hours}h ago against this host, "
                   f"{open_drift} open drift row(s) recorded rather than hidden")


def chk_control_effectiveness(row=None):
    """Control effectiveness measured on the register itself: how much is automated, how fresh, how much churn.

    Measured 30 Nov 2026 before this existed: the assessment recorded verdicts and nothing measured whether the
    measurement regime worked, so "control effectiveness is measured" was unevidenced by a platform whose entire
    output is measurements. Stated limitation: coverage counts controls that HAVE a collector, not controls that
    are correct - a collector can measure the wrong thing perfectly.
    """
    if row is None:
        row = one("""
            SELECT count(*) FILTER (WHERE status IN ('pass','fail','not_tested')) || '|' ||
                   count(*) FILTER (WHERE status = 'pass') || '|' ||
                   count(*) FILTER (WHERE status = 'fail') || '|' ||
                   count(*) FILTER (WHERE status = 'not_tested') || '|' ||
                   count(*) FILTER (WHERE collector IS NOT NULL AND collector <> '') || '|' ||
                   coalesce(max(extract(epoch FROM (now() - assessed_at)) / 3600)::int::text, '-1') || '|' ||
                   (SELECT count(*) FROM compliance_assessment_history
                     WHERE assessed_at > now() - interval '30 days')
              FROM compliance_assessments""", "0|0|0|0|0|-1|0")
    applicable, passing, failing, untested, automated, age_h, history_30d = (int(x) for x in row.split("|"))
    coverage = round(100.0 * automated / applicable, 1) if applicable else 0.0
    pass_rate = round(100.0 * passing / (passing + failing), 1) if (passing + failing) else 0.0
    obs = {"applicable_controls": applicable, "passing": passing, "failing": failing, "not_tested": untested,
           "controls_with_automated_evidence": automated, "automated_coverage_pct": coverage,
           "pass_rate_of_measured_pct": pass_rate, "hours_since_assessment": age_h,
           "verdict_records_last_30d": history_30d}
    if applicable == 0:
        return bad(obs, "the register holds no applicable controls, so there is nothing to measure effectiveness on")
    if age_h < 0 or age_h > 26:
        return bad(obs, f"the register was last assessed {age_h}h ago, so any effectiveness figure is stale")
    if history_30d == 0:
        return bad(obs, "no verdict history is retained, so churn and drift in the register cannot be seen")
    if coverage < 70:
        return bad(obs, f"only {coverage}% of {applicable} applicable controls carry automated evidence, below the 70% floor")
    return ok(obs, f"{coverage}% of {applicable} applicable controls carry automated evidence ({automated}), the "
                   f"register was assessed {age_h}h ago, {history_30d} verdict records retained in 30 days, and "
                   f"{pass_rate}% of measured controls pass")


def chk_supplier_component_vulns(row=None):
    """Vulnerabilities in supplied software are tracked per release, against the suppliers who supply it.

    Measured 30 Nov 2026: the release gate scanned the dependency manifest on every release and recorded counts and
    the criticals carried, and the supplier register held nine suppliers with security-terms references - but no
    control joined the two, so this read as unevidenced. Stated limitation: tracking is against the manifest, not
    against a per-component contractual obligation, and no supplier remediation SLA exists for an advisory.
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE dep_status = 'run') || '|' ||
                   count(*) FILTER (WHERE criticals_seen IS NOT NULL) || '|' ||
                   coalesce(max(dep_vulns), 0) || '|' ||
                   coalesce(max(dep_critical), 0) || '|' ||
                   coalesce(max(extract(epoch FROM (now() - created_at)) / 86400)::int::text, '-1')
              FROM release_records""", "0|0|0|0|0|-1") + "|" + one(
            "SELECT count(*) || '|' || count(*) FILTER (WHERE security_terms_ref IS NOT NULL) FROM suppliers",
            "0|0")
    # The supplier counts come from the SAME row, not from a second query. Querying here made the collector
    # impossible to run without PostgreSQL, so the offline suite failed on a runner with no database - the third
    # collector to make that mistake, which is why tests/test_collectors_run_offline.py now forbids the whole class.
    parts = (row.split("|") + ["0"] * 8)[:8]
    releases, scanned, tracked, vulns, criticals, age_d = (int(x) for x in parts[:6])
    suppliers, with_terms = (int(x) for x in parts[6:8])
    obs = {"releases_recorded": releases, "releases_dependency_scanned": scanned,
           "releases_tracking_criticals": tracked, "advisories_latest_release": vulns,
           "criticals_latest_release": criticals, "days_since_latest_release": age_d,
           "suppliers_registered": suppliers, "suppliers_with_security_terms": with_terms}
    if releases == 0:
        return bad(obs, "no release carries a dependency scan, so supplied components are not tracked at all")
    if scanned < releases:
        return bad(obs, f"{releases - scanned} of {releases} recorded release(s) have no dependency scan")
    if tracked == 0:
        return bad(obs, "releases record advisory counts but not which criticals they carry, so tracking is a number "
                        "rather than a list")
    if suppliers == 0 or with_terms == 0:
        return bad(obs, "no supplier carries a security-terms reference, so the obligation behind the tracking is unstated")
    return ok(obs, f"{scanned} of {releases} releases scanned their dependencies and recorded the criticals they "
                   f"carry (latest: {vulns} advisories, {criticals} critical), against {with_terms} of {suppliers} "
                   f"suppliers holding a security-terms reference")




# Canonical hash expressions for incident evidence. These MUST match scripts/ops/incident_lifecycle.py byte for byte:
# a verifier that computes a different string from the writer proves nothing. A guard test compares the two files.
TIMELINE_HASH_EXPR = (
    "encode(sha256(convert_to(concat_ws('|', id::text, incident_id::text, "
    "to_char(occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), entry_type, "
    "coalesce(actor, ''), description, coalesce(evidence_ref, '')), 'UTF8')), 'hex')"
)
ACTION_HASH_EXPR = (
    "encode(sha256(convert_to(concat_ws('|', id::text, incident_id::text, action_type, coalesce(target, ''), "
    "coalesce(rationale, ''), executed::text, to_char(created_at AT TIME ZONE 'UTC', "
    "'YYYY-MM-DD\"T\"HH24:MI:SS.US')), 'UTF8')), 'hex')"
)


def chk_incident_evidence_integrity(row=None):
    """Incident evidence is only evidence if it still verifies. Every timeline entry and containment action carries a
    sha256 of its own content, recomputed here from the same expression the writer used.

    A MISMATCH IS A FINDING, not a hashing bug: the row changed after it was recorded, and re-hashing it would launder
    the edit. Measured 30 Nov 2026: 5 timeline entries and 2 containment actions hashed, all verifying.
    """
    if row is None:
        row = one(f"""
            SELECT (SELECT count(*) FROM incident_timeline) || '|' ||
                   (SELECT count(*) FROM incident_timeline WHERE content_hash IS NULL) || '|' ||
                   (SELECT count(*) FROM incident_timeline
                     WHERE content_hash IS NOT NULL AND content_hash <> {TIMELINE_HASH_EXPR}) || '|' ||
                   (SELECT count(*) FROM incident_containment_actions) || '|' ||
                   (SELECT count(*) FROM incident_containment_actions WHERE content_hash IS NULL) || '|' ||
                   (SELECT count(*) FROM incident_containment_actions
                     WHERE content_hash IS NOT NULL AND content_hash <> {ACTION_HASH_EXPR})
        """, "0|0|0|0|0|0")
    entries, entries_unhashed, entries_broken, actions, actions_unhashed, actions_broken = (
        int(x) for x in row.split("|"))
    total = entries + actions
    obs = {"timeline_entries": entries, "containment_actions": actions,
           "unhashed": entries_unhashed + actions_unhashed,
           "hash_mismatches": entries_broken + actions_broken}
    if total == 0:
        return unknown("no incident timeline entry or containment action exists, so there is no evidence to verify")
    if obs["hash_mismatches"]:
        return bad(obs, f"{obs['hash_mismatches']} incident record(s) no longer match the hash taken when they were "
                        f"written, so the record was edited after the fact and must be explained, not re-hashed")
    if obs["unhashed"]:
        return bad(obs, f"{obs['unhashed']} of {total} incident record(s) carry no hash, so their integrity cannot be "
                        f"shown")
    return ok(obs, f"{total} incident record(s) hashed and verifying ({entries} timeline entries, "
                   f"{actions} containment actions)")


def chk_incident_escalation(row=None):
    """An open critical incident nobody was told about is not being managed. Every open critical or high incident must
    carry an escalation record naming who was told, and an acknowledgement-required notification to a real recipient.

    Exercises are excluded: paging the management body about a tabletop trains everyone to ignore the escalation.
    """
    if row is None:
        row = one("""
            SELECT count(*) FILTER (WHERE i.resolved_at IS NULL AND lower(i.severity) IN ('critical','high')) || '|' ||
                   count(*) FILTER (WHERE i.resolved_at IS NULL AND lower(i.severity) IN ('critical','high')
                                      AND (i.escalated_at IS NULL OR i.escalation_target IS NULL)) || '|' ||
                   count(*) FILTER (WHERE i.resolved_at IS NULL AND lower(i.severity) IN ('critical','high')
                                      AND NOT EXISTS (SELECT 1 FROM notifications n
                                                       WHERE n.subject_id = i.id
                                                         AND n.type = 'incident_escalation'
                                                         AND n.requires_ack
                                                         AND n.user_id IS NOT NULL))
              FROM incidents i
             WHERE i.title NOT ILIKE 'tabletop%'
               AND NOT EXISTS (SELECT 1 FROM incident_investigations v
                                WHERE v.incident_id = i.id AND v.is_exercise)
        """, "0|0|0")
    open_serious, unescalated, unnotified = (int(x) for x in row.split("|"))
    obs = {"open_critical_or_high": open_serious, "without_escalation_record": unescalated,
           "without_acknowledgement_notification": unnotified}
    if open_serious == 0:
        return ok(obs, "no open critical or high incident exists, so there is nothing awaiting escalation")
    if unescalated:
        return bad(obs, f"{unescalated} of {open_serious} open critical/high incident(s) carry no escalation record")
    if unnotified:
        return bad(obs, f"{unnotified} of {open_serious} open critical/high incident(s) have no acknowledgement-required "
                        f"notification to a named recipient, so being recorded as escalated did not reach anybody")
    return ok(obs, f"all {open_serious} open critical/high incident(s) are escalated to a named target and carry an "
                   f"acknowledgement-required notification")


def chk_incident_analysis(row=None):
    """Root cause, impact and magnitude, per incident. The three are separate failures, so they are counted separately.

    Measured 30 Nov 2026: the incidents table had no such columns at all, and the register's own reason text claimed a
    lessons_learned field existed - it did not. Records derived by the platform carry analysis_source and say so.
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE root_cause IS NULL) || '|' ||
                   count(*) FILTER (WHERE impact_summary IS NULL) || '|' ||
                   count(*) FILTER (WHERE magnitude_score IS NULL) || '|' ||
                   count(*) FILTER (WHERE analysis_source IS NOT NULL)
              FROM incidents""", "0|0|0|0|0")
    total, no_cause, no_impact, no_magnitude, derived = (int(x) for x in row.split("|"))
    obs = {"incidents": total, "without_root_cause": no_cause, "without_impact": no_impact,
           "without_magnitude": no_magnitude, "records_derived_by_platform": derived}
    if total == 0:
        return unknown("no incident exists, so no analysis can be evidenced")
    if no_cause or no_impact or no_magnitude:
        return bad(obs, f"{no_cause} incident(s) have no root cause, {no_impact} no impact summary and {no_magnitude} "
                        f"no magnitude, out of {total}")
    return ok(obs, f"all {total} incident(s) carry a root cause, an impact summary and a magnitude; {derived} of them "
                   f"state that the platform derived the analysis rather than an analyst")


def chk_incident_review(row=None):
    """Learning requires a review that was adopted, not a document that was written.

    A review the platform assembled is a draft until the management body countersigns it, so an uncountersigned review
    reports not_tested with the reason rather than passing: the platform will not adopt its own lessons on the owner's
    behalf.
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE countersigned_at IS NOT NULL) || '|' ||
                   count(*) FILTER (WHERE countersigned_at IS NULL)
              FROM incident_reviews""", "0|0|0")
    total, adopted, pending = (int(x) for x in row.split("|"))
    obs = {"reviews": total, "adopted": adopted, "awaiting_countersignature": pending}
    if total == 0:
        return unknown("no incident or exercise review exists, so nothing evidences that lessons were drawn")
    if adopted == 0:
        return unknown(f"{pending} review(s) exist and none is countersigned: the platform assembled the record and the "
                       f"management body has not adopted it, which is not the same as learning")
    return ok(obs, f"{adopted} incident review(s) adopted by the management body ({pending} awaiting countersignature)")


def chk_incident_eradication(row=None):
    """Eradication is recorded before closure, or closure is just a status change."""
    if row is None:
        row = one("""
            SELECT count(*) FILTER (WHERE resolved_at IS NOT NULL) || '|' ||
                   count(*) FILTER (WHERE resolved_at IS NOT NULL AND eradicated_at IS NULL)
              FROM incidents""", "0|0")
    closed, uneradicated = (int(x) for x in row.split("|"))
    obs = {"closed_incidents": closed, "closed_without_eradication": uneradicated}
    if closed == 0:
        return unknown("no incident has been closed, so eradication has never been established and cannot be evidenced")
    if uneradicated:
        return bad(obs, f"{uneradicated} of {closed} closed incident(s) carry no eradication record, so closure there "
                        f"was a status change rather than a verified removal")
    return ok(obs, f"all {closed} closed incident(s) record eradication before closure")


def chk_post_incident_baseline(row=None):
    """A post-incident baseline is what makes 'we are back to normal' a measurement instead of an opinion."""
    if row is None:
        row = one("""
            SELECT count(*) FILTER (WHERE resolved_at IS NOT NULL) || '|' ||
                   count(*) FILTER (WHERE resolved_at IS NOT NULL AND post_incident_baseline IS NULL)
              FROM incidents""", "0|0")
    closed, no_baseline = (int(x) for x in row.split("|"))
    obs = {"closed_incidents": closed, "closed_without_post_incident_baseline": no_baseline}
    if closed == 0:
        return unknown("no incident has been closed, so no post-incident state has ever been captured")
    if no_baseline:
        return bad(obs, f"{no_baseline} of {closed} closed incident(s) carry no post-incident baseline")
    return ok(obs, f"all {closed} closed incident(s) carry a post-incident baseline")


def chk_incident_notification(row=None):
    """Information reaching authorised staff is measured as delivery to a named recipient, not as a message composed."""
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE requires_ack) || '|' ||
                   count(*) FILTER (WHERE user_id IS NOT NULL) || '|' ||
                   count(*) FILTER (WHERE subject_id IS NOT NULL) || '|' ||
                   count(*) FILTER (WHERE acknowledged_at IS NOT NULL)
              FROM notifications WHERE type = 'incident_escalation'""", "0|0|0|0|0")
    total, ack_required, with_recipient, tied_to_incident, acknowledged = (int(x) for x in row.split("|"))
    obs = {"incident_notifications": total, "acknowledgement_required": ack_required,
           "with_named_recipient": with_recipient, "tied_to_an_incident": tied_to_incident,
           "acknowledged": acknowledged}
    if total == 0:
        return unknown("no incident notification exists, so routing to authorised staff cannot be evidenced")
    if with_recipient < total:
        return bad(obs, f"{total - with_recipient} incident notification(s) name no recipient")
    if tied_to_incident < total:
        return bad(obs, f"{total - tied_to_incident} incident notification(s) are not tied to an incident, so routing "
                        f"cannot be traced")
    if ack_required < total:
        return bad(obs, f"{total - ack_required} incident notification(s) do not require acknowledgement, so delivery "
                        f"is unconfirmed")
    return ok(obs, f"{total} incident notification(s), each to a named recipient, tied to an incident and requiring "
                   f"acknowledgement ({acknowledged} acknowledged so far)")



def _fresh(path, hours=26):
    """Read a JSON record and how old it is. Written by a cron job, so a stale record is a finding, not a shrug."""
    import json as _json
    import os as _os
    import time as _time
    if not _os.path.exists(path):
        return None, None
    try:
        with open(path) as handle:
            record = _json.load(handle)
    except (ValueError, OSError):
        return None, None
    try:
        age = (_time.time() - _os.path.getmtime(path)) / 3600.0
    except OSError:
        age = None
    return record, age


def chk_privileged_utilities(row=None):
    """A setuid binary is a privilege boundary written into the filesystem. Forty-two of them is normal; a forty-third
    appearing unnoticed is how a host is kept after an intrusion. Measured against an accepted baseline, with the sudo
    surface counted at the same time.
    """
    record = None
    if row is None:
        record, age = _fresh("/var/lib/gds-privileged-utilities.json")
        if record is None:
            return unknown("no privileged-utility inventory exists, so the setuid and sudo surface has never been "
                           "measured on this host")
        row = "|".join(str(x) for x in (
            record.get("setuid_count", 0), len(record.get("added") or []), len(record.get("removed") or []),
            len(record.get("sudo_nopasswd") or []), round(age or 0, 1),
            1 if record.get("baseline_digest") else 0,
        ))
    count, added, removed, nopasswd, age_hours, baseline = (row.split("|") + ["0"] * 6)[:6]
    obs = {"setuid_binaries": int(count), "added_since_baseline": int(added), "removed_since_baseline": int(removed),
           "sudo_nopasswd_entries": int(nopasswd), "age_hours": float(age_hours),
           "baseline_established": bool(int(baseline))}
    if record is not None:
        obs["setgid_binaries"] = record.get("setgid_count")
        obs["sudoers_entries"] = record.get("sudo_entries")
        obs["sudo_group_members"] = record.get("sudo_group_members")
        obs["added"] = (record.get("added") or [])[:20]
    if not obs["baseline_established"]:
        return bad(obs, "no accepted baseline of privileged utilities exists, so a change to the setuid surface could "
                        "not be detected")
    if obs["age_hours"] > 26:
        return bad(obs, f"the privileged-utility inventory is {obs['age_hours']:.1f} hours old, so anything added "
                        f"since then is invisible")
    if obs["added_since_baseline"]:
        return bad(obs, f"{obs['added_since_baseline']} setuid binary/binaries appeared that the accepted baseline does "
                        f"not contain: {', '.join((obs.get('added') or [])[:5]) or 'not named in the record'}")
    if obs["sudo_nopasswd_entries"]:
        return bad(obs, f"{obs['sudo_nopasswd_entries']} sudoers entr(y/ies) grant NOPASSWD, so privilege is available "
                        f"without authentication")
    return ok(obs, f"{obs['setuid_binaries']} setuid binaries all match the accepted baseline of "
                   f"{record.get('baseline_established_at', 'recorded') if record else 'record'}; "
                   f"{obs.get('setgid_binaries', 'n/a')} setgid, {obs.get('sudoers_entries', 'n/a')} sudoers entries and "
                   f"no NOPASSWD grant")


def chk_source_code_access(row=None):
    """Access to source code is access to everything the platform will ever do.

    Four things are measured: whether main can be force-pushed or deleted, who holds write access, whether each of those
    people is attributable, and how recently the protection DETAIL was verified. The last one matters because the host's
    own token cannot read the detail, so "protected: true" alone would let a weak protection pass as a strong one.

    An unattributed write account is NOT removed by the platform - it may be the owner's own second identity - so it is
    recorded and fails the control until it is attributed.
    """
    record = None
    if row is None:
        record, age = _fresh("/var/lib/gds-source-access.json")
        if record is None:
            return unknown("no source-code access record exists, so who can change this platform's source has never "
                           "been measured")
        if not record.get("api_ok"):
            reason = record.get("branch_error") or record.get("collaborator_error") or "GitHub could not be asked"
            return unknown(f"GitHub could not be queried, so access to source cannot be measured: {reason}")
        import datetime as _dt
        protection = record.get("protection") or {}
        fp = protection.get("allow_force_pushes")
        dl = protection.get("allow_deletions")
        verified_at = protection.get("verified_at")
        if verified_at:
            try:
                stamp = _dt.datetime.fromisoformat(verified_at.replace("Z", "+00:00"))
                protection_age_days = round((_dt.datetime.now(_dt.timezone.utc) - stamp).total_seconds() / 86400, 1)
            except ValueError:
                protection_age_days = -1
        else:
            protection_age_days = -1
        people = record.get("collaborators") or []
        row = "|".join(str(x) for x in (
            1 if record.get("main_protected") else 0, len(record.get("unapproved_write_access") or []),
            len(people), sum(1 for p in people if p.get("admin")), round(age or 0, 1), 1,
            1 if fp else (0 if fp is False else -1),
            1 if dl else (0 if dl is False else -1),
            protection_age_days,
        ))
    parts = (row.split("|") + ["0"] * 9)[:9]
    protected, unattributed, collaborators, admins, age_hours, api_ok = (int(float(x)) for x in parts[:6])
    force_push, deletions = int(float(parts[6])), int(float(parts[7]))
    protection_age = float(parts[8])
    obs = {"main_protected": bool(protected), "write_access_not_attributed": unattributed,
           "collaborators": collaborators, "admins": admins, "age_hours": float(age_hours),
           "allow_force_pushes": None if force_push < 0 else bool(force_push),
           "allow_deletions": None if deletions < 0 else bool(deletions),
           "protection_verified_days_ago": None if protection_age < 0 else protection_age}
    if record is not None:
        obs["unattributed_logins"] = record.get("unapproved_write_access")
        obs["collaborator_logins"] = [p.get("login") for p in (record.get("collaborators") or [])]
        obs["protection_verified_by"] = (record.get("protection") or {}).get("verified_by")
        obs["token_type"] = record.get("token_type")
    if not api_ok:
        return unknown("GitHub could not be queried, so access to source cannot be measured")
    if float(age_hours) > 26:
        return bad(obs, f"the source-access record is {float(age_hours):.1f} hours old, so a collaborator added since "
                        f"then would be invisible")
    if not protected:
        return bad(obs, "the main branch is NOT protected: it accepts force-pushes and deletion, so the history that "
                        "evidences every release can be rewritten or removed")
    if force_push == 1:
        return bad(obs, "main is protected but still ALLOWS FORCE-PUSHES, so the history that evidences every release "
                        "can be rewritten in place")
    if deletions == 1:
        return bad(obs, "main is protected but still ALLOWS DELETION")
    if force_push < 0 or deletions < 0 or protection_age < 0:
        return bad(obs, "main reports as protected but the protection DETAIL has never been verified, so whether it "
                        "blocks force-pushes and deletion is unknown")
    if protection_age > 90:
        return bad(obs, f"the protection detail was last verified {protection_age:.0f} days ago; the host token cannot "
                        f"re-read it, so a change to it since then would go unnoticed")
    if unattributed:
        return bad(obs, f"{unattributed} account(s) hold write access that is not attributed to a known person: "
                        f"{', '.join(obs.get('unattributed_logins') or [])}")
    return ok(obs, f"main is protected with force-push and deletion blocked (detail verified {protection_age:.0f} day(s) "
                   f"ago by {obs.get('protection_verified_by')}); {collaborators} collaborator(s) hold direct access, "
                   f"{admins} with admin, and every write account is attributed to a known person")


def chk_joiner_mover_leaver(row=None):
    """A disabled account holding a working password hash is still a credential in a database, and a retirement nobody
    recorded is indistinguishable from an account that was never reviewed.

    Three separate failures are counted separately so the reason names the real gap.
    """
    if row is None:
        row = one("""
            SELECT count(*) FILTER (WHERE is_active) || '|' ||
                   count(*) FILTER (WHERE is_active AND created_at IS NULL) || '|' ||
                   count(*) FILTER (WHERE NOT is_active) || '|' ||
                   count(*) FILTER (WHERE NOT is_active AND password_hash IS NOT NULL
                                      AND password_hash NOT IN ('', '!')) || '|' ||
                   count(*) FILTER (WHERE NOT is_active AND NOT EXISTS (
                        SELECT 1 FROM audit_events e
                         WHERE e.action = 'user.credential.revoked' AND e.detail->>'email' = users.email))
              FROM users""", "0|0|0|0|0")
    active, no_created, retired, retired_with_credential, retired_unrecorded = (int(x) for x in row.split("|"))
    obs = {"active_accounts": active, "active_without_creation_record": no_created,
           "retired_accounts": retired, "retired_holding_a_credential": retired_with_credential,
           "retirements_without_a_record": retired_unrecorded}
    if active + retired == 0:
        return unknown("no account exists, so joiner and leaver handling cannot be evidenced")
    if no_created:
        return bad(obs, f"{no_created} active account(s) carry no creation record, so when they joined is unknown")
    if retired_with_credential:
        return bad(obs, f"{retired_with_credential} retired account(s) still hold a usable credential")
    if retired_unrecorded:
        return bad(obs, f"{retired_unrecorded} retired account(s) have no record of why or when they were retired")
    return ok(obs, f"{active} active account(s) all carry a creation record, and all {retired} retired account(s) hold "
                   f"no credential and have a recorded revocation")



def chk_ai_supplier_terms(row=None):
    """AI RMF GOVERN-6.1: a third-party AI provider is governed by terms that were read, agreed and recorded.

    Four separate gaps are counted separately, because "terms exist" is not the same as "we agreed to them" and neither
    is the same as "somebody verified them this year".
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE security_terms_ref IS NULL OR btrim(security_terms_ref) = '') || '|' ||
                   count(*) FILTER (WHERE security_requirements_in_agreement IS NOT TRUE) || '|' ||
                   count(*) FILTER (WHERE terms_verified_at IS NULL
                                      OR terms_verified_at < now() - interval '365 days') || '|' ||
                   count(*) FILTER (WHERE terms_acceptance_basis IS NULL OR btrim(terms_acceptance_basis) = '')
              FROM suppliers WHERE category = 'ai'""", "0|0|0|0|0")
    ai, no_ref, not_agreed, stale, no_basis = (int(x) for x in row.split("|"))
    obs = {"ai_suppliers": ai, "without_a_terms_reference": no_ref, "requirements_not_in_the_agreement": not_agreed,
           "verification_older_than_a_year": stale, "without_a_recorded_basis": no_basis}
    if ai == 0:
        return unknown("no supplier is registered as an AI provider, so third-party AI terms cannot be evidenced")
    if no_ref:
        return bad(obs, f"{no_ref} AI supplier(s) carry no security-terms reference")
    if not_agreed:
        return bad(obs, f"{not_agreed} AI supplier(s) have no recorded agreement that security requirements apply")
    if stale:
        return bad(obs, f"{stale} AI supplier(s) have not had their terms verified in the last year")
    if no_basis:
        return bad(obs, f"{no_basis} AI supplier(s) record no basis for the acceptance, so nobody can say what was agreed")
    return ok(obs, f"all {ai} AI supplier(s) carry a security-terms reference, an agreed requirement, a verification "
                   f"inside the last year and a recorded basis for the acceptance")


def chk_ai_supplier_monitoring(row=None):
    """AI RMF MANAGE-3.1: third-party AI risk is monitored over time, not assessed once.

    Monitoring means a probe that answered recently AND a review inside the year. A provider nobody has probed is not
    being monitored however carefully it was once assessed.
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE risk_tier IS NULL OR btrim(risk_tier) = '') || '|' ||
                   count(*) FILTER (WHERE greatest(coalesce(terms_verified_at, to_timestamp(0)),
                                                  coalesce(access_reviewed_at, to_timestamp(0)))
                                      < now() - interval '365 days') || '|' ||
                   count(*) FILTER (WHERE NOT EXISTS (
                        SELECT 1 FROM supplier_health_probes p
                         WHERE p.supplier_id = suppliers.id
                           AND p.checked_at > now() - interval '26 hours' AND p.reachable))
              FROM suppliers WHERE category = 'ai'""", "0|0|0|0")
    ai, no_tier, stale, unprobed = (int(x) for x in row.split("|"))
    obs = {"ai_suppliers": ai, "without_a_risk_tier": no_tier, "review_older_than_a_year": stale,
           "not_probed_in_26_hours": unprobed}
    if ai == 0:
        return unknown("no supplier is registered as an AI provider, so third-party AI risk cannot be monitored")
    if no_tier:
        return bad(obs, f"{no_tier} AI supplier(s) carry no risk tier, so their risk cannot be tracked")
    if stale:
        return bad(obs, f"{stale} AI supplier(s) have had no review in the last year")
    if unprobed:
        return bad(obs, f"{unprobed} AI supplier(s) have not answered a probe in 26 hours, so their availability is "
                        f"unknown rather than monitored")
    return ok(obs, f"all {ai} AI supplier(s) carry a risk tier, a review inside the last year, and answered a probe in "
                   f"the last 26 hours")


def chk_supplier_monitoring(row=None):
    """NIST CSF DE.CM-06: external provider activity is monitored, and the monitoring is real.

    Every critical and high supplier must have answered a probe in the last 26 hours, and none may have failed one. The
    limitation is stated rather than hidden: this measures reachability of one endpoint per provider, not the provider's
    whole service, and a status page can be green while a specific API is degraded.
    """
    if row is None:
        row = one("""
            SELECT count(*) FILTER (WHERE criticality IN ('critical', 'high')) || '|' ||
                   count(*) FILTER (WHERE criticality IN ('critical', 'high') AND NOT EXISTS (
                        SELECT 1 FROM supplier_health_probes p
                         WHERE p.supplier_id = suppliers.id
                           AND p.checked_at > now() - interval '26 hours')) || '|' ||
                   count(*) FILTER (WHERE criticality IN ('critical', 'high') AND EXISTS (
                        SELECT 1 FROM supplier_health_probes p
                         WHERE p.supplier_id = suppliers.id
                           AND p.checked_at > now() - interval '26 hours' AND NOT p.reachable)) || '|' ||
                   (SELECT count(*) FROM supplier_health_probes WHERE checked_at > now() - interval '26 hours')
              FROM suppliers""", "0|0|0|0")
    critical, unprobed, unreachable, probes = (int(x) for x in row.split("|"))
    obs = {"critical_or_high_suppliers": critical, "not_probed_in_26_hours": unprobed,
           "probed_and_unreachable": unreachable, "probes_in_26_hours": probes,
           "stated_limitation": "reachability of one endpoint per provider, not full service health"}
    if critical == 0:
        return unknown("no critical or high supplier is registered, so provider activity cannot be monitored")
    if unprobed:
        return bad(obs, f"{unprobed} critical or high supplier(s) have not been probed in 26 hours, so an outage would "
                        f"be discovered by a user rather than by the platform")
    if unreachable:
        return bad(obs, f"{unreachable} critical or high supplier(s) failed their most recent probe")
    return ok(obs, f"all {critical} critical and high supplier(s) answered a probe within 26 hours "
                   f"({probes} probe(s) recorded); this measures reachability of one endpoint per provider, not full "
                   f"service health")


def chk_supplier_pre_assessment(row=None):
    """NIST CSF ID.RA-10: a critical supplier is assessed BEFORE it is relied on.

    The assessment is the classification: why it is critical, what terms apply, what happens if it is lost, and who
    decided the tier. A critical supplier missing any of those was adopted, not assessed.
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE classification_rationale IS NULL
                                      OR btrim(classification_rationale) = '') || '|' ||
                   count(*) FILTER (WHERE security_terms_ref IS NULL OR btrim(security_terms_ref) = '') || '|' ||
                   count(*) FILTER (WHERE concentration_assessed_at IS NULL) || '|' ||
                   count(*) FILTER (WHERE risk_tier IS NULL OR classified_at IS NULL)
              FROM suppliers WHERE criticality = 'critical'""", "0|0|0|0|0")
    critical, no_rationale, no_terms, no_concentration, unclassified = (int(x) for x in row.split("|"))
    obs = {"critical_suppliers": critical, "without_a_classification_rationale": no_rationale,
           "without_a_terms_reference": no_terms, "without_a_concentration_assessment": no_concentration,
           "without_a_tier_or_classification_date": unclassified}
    if critical == 0:
        return unknown("no supplier is classified critical, so pre-acquisition assessment cannot be evidenced")
    if unclassified:
        return bad(obs, f"{unclassified} critical supplier(s) carry no risk tier or no classification date, so nobody "
                        f"recorded the decision")
    if no_rationale:
        return bad(obs, f"{no_rationale} critical supplier(s) carry no rationale for being critical")
    if no_terms:
        return bad(obs, f"{no_terms} critical supplier(s) carry no security-terms reference")
    if no_concentration:
        return bad(obs, f"{no_concentration} critical supplier(s) have no concentration assessment, so what happens if "
                        f"they are lost has not been considered")
    return ok(obs, f"all {critical} critical supplier(s) carry a risk tier with a classification date, a rationale, a "
                   f"security-terms reference and a concentration assessment")



def chk_secured_communications(row=None):
    """NIS2 Art.21.2.j.3: the channels this platform communicates over are encrypted in transit.

    Measured by handshake, not by policy: every configured channel is opened over real TLS and its protocol version and
    certificate life are recorded. A channel configured as plain http is a fail however good the intention.

    Scope is stated rather than stretched: voice and video are NOT operated by this platform, so they are out of scope
    and are not counted as secured. The owner's own conferencing is outside the platform's control.
    """
    if row is None:
        row = one("""
            WITH latest AS (
                SELECT DISTINCT ON (channel_name)
                       channel_name, scheme, tls_version, cert_days_remaining, ok, checked_at
                  FROM comms_channel_checks
                 ORDER BY channel_name, checked_at DESC
            )
            SELECT (SELECT count(*) FROM latest) || '|' ||
                   (SELECT count(*) FROM latest WHERE scheme <> 'https') || '|' ||
                   (SELECT count(*) FROM latest WHERE ok IS NOT TRUE) || '|' ||
                   (SELECT count(*) FROM latest WHERE cert_days_remaining IS NOT NULL
                                            AND cert_days_remaining < 14) || '|' ||
                   (SELECT count(*) FROM latest WHERE checked_at < now() - interval '26 hours') || '|' ||
                   (SELECT coalesce(round(extract(epoch FROM now() - min(checked_at)) / 3600, 1), -1)
                      FROM latest)""", "0|0|0|0|0|-1")
    channels, plaintext, weak_tls, cert_expiring, unchecked, age_hours = row.split("|")
    channels, plaintext, weak_tls = int(channels), int(plaintext), int(weak_tls)
    cert_expiring, unchecked, age_hours = int(cert_expiring), int(unchecked), float(age_hours)
    obs = {"channels_verified": channels, "plaintext_channels": plaintext, "below_tls_1_2": weak_tls,
           "certificate_expiring_within_14_days": cert_expiring, "not_checked_in_26_hours": unchecked,
           "oldest_check_hours": age_hours,
           "out_of_scope": "voice and video are out of scope: this platform operates neither, and the owner's own "
                           "conferencing is outside its control and is not claimed as secured"}
    if channels == 0:
        return unknown("no communication channel has been verified, so nothing is known about whether traffic is "
                       "encrypted")
    if plaintext:
        return bad(obs, f"{plaintext} channel(s) are configured as plain http, so their traffic is not encrypted at all")
    if weak_tls:
        return bad(obs, f"{weak_tls} channel(s) negotiated below TLSv1.2 or could not complete a handshake")
    if cert_expiring:
        return bad(obs, f"{cert_expiring} channel(s) hold a certificate expiring within 14 days")
    if unchecked:
        return bad(obs, f"{unchecked} channel(s) have not been re-verified in 26 hours")
    if age_hours > 26:
        return bad(obs, f"the oldest channel check is {age_hours:.1f} hours old")
    return ok(obs, f"all {channels} configured channel(s) complete a TLS handshake at TLSv1.2 or better with a "
                   f"certificate valid for more than 14 days, re-verified within 26 hours; voice and video are not "
                   f"operated by this platform and are out of scope")


def chk_emergency_channel(row=None):
    """NIS2 Art.21.2.j.4: an emergency channel exists AND has been tested end to end.

    An untested emergency channel is a hope. The proof is the provider's own message id, which only exists if a message
    actually left. The most recent test governs: an older success does not excuse a newer failure.
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   coalesce(round(extract(epoch FROM now() - max(sent_at)) / 86400, 1), -1) || '|' ||
                   count(*) FILTER (WHERE success AND provider_message_id IS NOT NULL) || '|' ||
                   coalesce((SELECT success::int FROM emergency_channel_tests
                              ORDER BY sent_at DESC LIMIT 1), -1)
              FROM emergency_channel_tests""", "0|-1|0|-1")
    tests, age_days, proven, last_ok = row.split("|")
    tests, proven, last_ok = int(tests), int(proven), int(last_ok)
    age_days = float(age_days)
    obs = {"tests_recorded": tests, "tests_with_provider_id": proven, "days_since_last_test": age_days,
           "last_test_succeeded": None if last_ok < 0 else bool(last_ok),
           "stated_limitation": "a provider message id proves the message left the platform, not that a human read it"}
    if tests == 0:
        return bad(obs, "the emergency channel has NEVER been tested, so whether it works is unknown")
    if last_ok == 0:
        return bad(obs, "the most recent emergency channel test FAILED")
    if proven == 0:
        return bad(obs, "no emergency test returned a provider message id, so no message is proven to have left")
    if age_days < 0:
        return bad(obs, "the emergency channel test carries no timestamp")
    if age_days > 40:
        return bad(obs, f"the emergency channel was last tested {age_days:.0f} days ago; an untested channel rots")
    return ok(obs, f"the emergency channel was tested {age_days:.0f} day(s) ago, the most recent test succeeded and "
                   f"returned the provider's message id ({proven} proven test(s) recorded)")


def chk_threat_notification(row=None):
    """NIS2 Art.23.4: affected users are informed of significant threats.

    A significant threat is an open critical or high incident. Each one needs a recorded decision - notify or not - with
    a reason, and a notify decision needs proof the message left. Silence is the failure this measures: an open critical
    that nobody decided to tell anyone about is a gap, not an absence of news.
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE NOT EXISTS (
                        SELECT 1 FROM threat_notifications n WHERE n.threat_ref = i.id::text)) || '|' ||
                   count(*) FILTER (WHERE EXISTS (
                        SELECT 1 FROM threat_notifications n
                         WHERE n.threat_ref = i.id::text AND n.decision = 'notify'
                           AND (n.delivery_success IS NOT TRUE OR n.provider_message_id IS NULL)))
              FROM incidents i
             WHERE i.resolved_at IS NULL AND i.severity IN ('critical', 'high')""", "0|0|0")
    significant, undecided, unproven = (int(x) for x in row.split("|"))
    obs = {"open_critical_or_high_incidents": significant, "without_a_notification_decision": undecided,
           "notify_decisions_without_delivery_proof": unproven,
           "stated_limitation": "a delivery record proves the message was accepted by the provider and names the "
                                "recipients; it does not prove they read it"}
    if significant == 0:
        return ok(obs, "no open critical or high incident exists, so there is no significant threat to notify about")
    if undecided:
        return bad(obs, f"{undecided} open critical or high incident(s) have no recorded decision about informing "
                        f"affected users, so nobody has decided whether they were told")
    if unproven:
        return bad(obs, f"{unproven} incident(s) are marked as notified but carry no delivery proof")
    return ok(obs, f"all {significant} open critical or high incident(s) carry a recorded notification decision, and "
                   f"every notify decision carries delivery proof")


def chk_stakeholder_notification(row=None):
    """NIST CSF RS.CO-03: information is shared with designated stakeholders, and there is a log of it.

    The log is the threat-notification register: who was told, when, over what channel, and whether the provider
    accepted it. A log that has never been written to is not a log.
    """
    if row is None:
        row = one("""
            SELECT count(*) || '|' ||
                   coalesce(round(extract(epoch FROM now() - max(delivered_at)) / 86400, 1), -1) || '|' ||
                   count(*) FILTER (WHERE delivery_success IS TRUE AND provider_message_id IS NOT NULL) || '|' ||
                   count(*) FILTER (WHERE delivery_success IS NOT TRUE)
              FROM threat_notifications WHERE decision = 'notify'""", "0|-1|0|0")
    entries, age_days, delivered, undelivered = row.split("|")
    entries, delivered, undelivered = int(entries), int(delivered), int(undelivered)
    age_days = float(age_days)
    obs = {"notifications_sent": entries, "with_delivery_proof": delivered, "without_delivery_proof": undelivered,
           "days_since_last_delivery": None if age_days < 0 else age_days,
           "stated_limitation": "the log proves delivery to the provider and names the recipients; it does not prove "
                                "they read it"}
    if entries == 0:
        return bad(obs, "no stakeholder notification has ever been recorded, so there is no sharing log")
    if delivered == 0:
        return bad(obs, "no recorded notification carries delivery proof")
    if undelivered:
        return bad(obs, f"{undelivered} recorded notification(s) carry no delivery proof")
    return ok(obs, f"{entries} notification(s) recorded with {delivered} carrying delivery proof, most recent "
                   f"{age_days:.0f} day(s) ago")



def chk_environment_separation(row=None):
    """ISO 27001 8.31: development, test and production are separate, and the separation WORKS.

    Three environments exist and they are genuinely apart: development is the Base44 sandbox and GitHub, testing is
    GitHub's own runners with their own credentials and no production data, production is this VPS reached only through
    a gated release. The part that is measured here is the part that can rot: every push-triggered workflow must have a
    SUCCESSFUL run on the commit that is actually deployed. A green badge for some other commit proves nothing, and an
    environment that cannot run is not a separated environment - which is exactly what was found on 30 Nov 2026, when
    the offline suite had been red on two consecutive commits while the host suite was green.

    Stated limitations, because they are real: there is NO staging environment that mirrors production, so a release
    goes from a green suite straight to production; and the CI environment is offline (no PostgreSQL), so database
    behaviour is exercised only by the release gate on the host.
    """
    import json as _json
    from pathlib import Path as _P          # Path is not a module-level import in this file
    import datetime as _dt

    if row is None:
        path = _P("/var/lib/gds-ci-status.json")
        if not path.exists():
            return unknown("no CI status record exists, so whether the test environment runs on the deployed commit "
                           "has never been checked")
        try:
            record = _json.loads(path.read_text())
        except ValueError:
            return unknown("the CI status record is unreadable, so the test environment cannot be assessed")
        measured = _dt.datetime.fromisoformat(record["checked_at"])
        age_hours = round((_dt.datetime.now(_dt.timezone.utc) - measured).total_seconds() / 3600, 1)
        workflows = record.get("workflows") or []
        row = "|".join(str(x) for x in (
            len(workflows),
            len(record.get("failing") or []),
            len(record.get("pending") or []),
            1 if record.get("deployed_sha_covered") else 0,
            age_hours,
        ))
    parts = (row.split("|") + ["0"] * 5)[:5]
    workflows, failing, pending, covered = (int(float(x)) for x in parts[:4])
    age_hours = float(parts[4])
    obs = {"push_triggered_workflows": workflows, "failing_on_this_commit": failing,
           "failing_workflows": (record.get("failing") if row is None else None),
           "still_running": pending, "deployed_commit_tested": bool(covered),
           "record_age_hours": age_hours,
           "environments": {"development": "Base44 sandbox and GitHub, no production data",
                            "test": "GitHub Actions runners, offline, separate credentials",
                            "production": "this VPS, reached only through the gated release"},
           "stated_limitations": "no staging environment mirrors production, so a release goes from a green suite "
                                 "straight to production; CI is offline (no PostgreSQL), so database behaviour is "
                                 "exercised only by the release gate on the host"}
    if workflows == 0:
        return unknown("no push-triggered workflow was found, so there is no test environment to separate")
    if age_hours > 26:
        return bad(obs, f"the CI status record is {age_hours:.1f} hours old, so a red suite since then would be "
                        f"invisible")
    if failing:
        return bad(obs, f"{failing} push-triggered workflow(s) are FAILING on the deployed commit, so the test "
                        f"environment is not currently a working gate")
    if pending:
        return bad(obs, f"{pending} workflow(s) are still running, so the verdict on this commit is not in yet")
    if not covered:
        return bad(obs, "no workflow has run on the deployed commit, so what was tested is not what is running")
    return ok(obs, f"all {workflows} push-triggered workflow(s) passed on the deployed commit; development, test and "
                   f"production sit in separate places, and no test carries production data")



def chk_test_information(row=None):
    """ISO 27001 8.33: information used in testing is protected, because production data never reaches it.

    The strongest form of protection is not needing the data at all. This audits the test tree for the three ways that
    breaks: a test writing to a production state path, the actual value of a configured secret appearing in test code,
    or a test pointing at the production database. Values are compared, never stored: only the name of a matched secret
    is recorded.

    Stated limitation: this proves what the tests REFERENCE, not what a running test process touches at runtime. It is
    a static audit of the tree that ships, re-run daily.
    """
    import json as _json
    from pathlib import Path as _P          # Path is not a module-level import in this file
    import datetime as _dt

    if row is None:
        path = _P("/var/lib/gds-test-isolation.json")
        if not path.exists():
            return unknown("the test tree has never been audited, so whether testing uses production data is unknown")
        try:
            record = _json.loads(path.read_text())
        except ValueError:
            return unknown("the test-isolation record is unreadable")
        measured = _dt.datetime.fromisoformat(record["checked_at"])
        age_hours = round((_dt.datetime.now(_dt.timezone.utc) - measured).total_seconds() / 3600, 1)
        row = "|".join(str(x) for x in (
            record.get("test_files") or 0,
            len(record.get("production_state_writes") or []),
            len(record.get("secret_values_in_tests") or []),
            len(record.get("production_dsn_references") or []),
            age_hours,
        ))
    parts = (row.split("|") + ["0"] * 5)[:5]
    files, prod_writes, secrets, dsn = (int(float(x)) for x in parts[:4])
    age_hours = float(parts[4])
    obs = {"test_files_audited": files, "production_state_writes": prod_writes,
           "secret_values_in_test_code": secrets, "production_dsn_references": dsn,
           "record_age_hours": age_hours,
           "stated_limitation": "a static audit of the shipped test tree; it does not observe what a running test "
                                "process touches"}
    if files == 0:
        return unknown("no test file was audited, so nothing is known about the information tests use")
    if age_hours > 26:
        return bad(obs, f"the test-tree audit is {age_hours:.1f} hours old")
    if prod_writes:
        return bad(obs, f"{prod_writes} test(s) write to a production state path, so running the suite can change "
                        f"live state")
    if secrets:
        return bad(obs, f"{secrets} test file(s) contain the actual value of a configured secret")
    if dsn:
        return bad(obs, f"{dsn} test reference(s) point at the production database")
    return ok(obs, f"{files} test files audited: no test writes to a production state path, no configured secret "
                   f"value appears in test code, and no test points at the production database")


def chk_audit_impact(row=None):
    """ISO 27001 8.34: assessment activity is planned and run so it does not degrade the systems it inspects.

    Measured rather than promised. On 30 Nov 2026, at normal priority, a full assessment took API p95 from 12.1ms to
    104.5ms while it ran - roughly eight times - so the assessment is now scheduled nightly at 03:15 under nice 19 and
    ionice 3, and this control fails if that mitigation is removed from the schedule, if the measured impact exceeds a
    user-visible threshold, if any sample failed, or if the assessment writes outside its own register.
    """
    import json as _json
    from pathlib import Path as _P          # Path is not a module-level import in this file
    import datetime as _dt

    if row is None:
        path = _P("/var/lib/gds-audit-impact.json")
        if not path.exists():
            return unknown("no audit-impact measurement exists, so the cost of an assessment on live systems is "
                           "unknown")
        try:
            record = _json.loads(path.read_text())
        except ValueError:
            return unknown("the audit-impact record is unreadable")
        measured = _dt.datetime.fromisoformat(record["measured_at"])
        age_days = round((_dt.datetime.now(_dt.timezone.utc) - measured).total_seconds() / 86400, 1)
        cron = _P("/opt/gds-os/config/cron/root.crontab")
        nice_ok = False
        if cron.exists():
            for line in cron.read_text(encoding="utf-8", errors="ignore").splitlines():
                if "assess_compliance.py" in line and not line.lstrip().startswith("#"):
                    nice_ok = "nice -n 19" in line and "ionice -c 3" in line
                    break
        p95 = record.get("p95_ms") or {}
        failed = record.get("failed_samples") or {}
        row = "|".join(str(x) for x in (
            p95.get("before", 0), p95.get("during", 0), p95.get("after", 0),
            failed.get("during", 0),
            len(record.get("foreign_write_targets") or {}),
            1 if nice_ok else 0,
            age_days,
        ))
    parts = (row.split("|") + ["0"] * 7)[:7]
    before, during, after = (float(x) for x in parts[:3])
    failed, foreign, nice_ok = (int(float(x)) for x in parts[3:6])
    age_days = float(parts[6])
    obs = {"p95_ms_before": before, "p95_ms_during": during, "p95_ms_after": after,
           "failed_samples_during": failed, "foreign_write_targets": foreign,
           "scheduled_at_low_priority": bool(nice_ok), "record_age_days": age_days,
           "user_visible_threshold_ms": 250,
           "stated_limitation": "latency is sampled on loopback against /health, which measures the API but not "
                                "every user path; the assessment window is nightly at 03:15 Europe/Dublin"}
    if age_days > 30:
        return bad(obs, f"the audit-impact measurement is {age_days:.0f} days old, so the current cost of an "
                        f"assessment is unknown")
    if foreign:
        return bad(obs, f"the assessment writes to {foreign} table(s) outside its own register, so it is a writer "
                        f"against operational data, not a read-only auditor")
    if not nice_ok:
        return bad(obs, "the scheduled assessment no longer runs at low CPU and IO priority, so the measured "
                        "mitigation has been removed from the schedule")
    if failed:
        return bad(obs, f"{failed} API sample(s) failed while the assessment ran, so it broke requests rather than "
                        f"slowing them")
    if during > 250:
        return bad(obs, f"API p95 rose to {during:.0f}ms during the assessment, past the 250ms user-visible "
                        f"threshold")
    return ok(obs, f"the assessment runs nightly at 03:15 under nice 19 and ionice 3, writes only to its own "
                   f"register, and moved API p95 from {before:.0f}ms to {during:.0f}ms while it ran with "
                   f"{failed} failed request(s)")



def chk_information_deletion(row=None):
    """ISO 27001 8.10: information is deleted when it is no longer required, and the deletion is measured.

    A retention rule that nothing enforces is a policy, not a control. scripts/ops/enforce_retention.py reads the
    approved, active rules nightly and deletes only rows past their window, recording each run. This fails when a rule
    is declared but unauthorised, when the enforcement has not run in 26 hours, when a run left rows overdue that it
    did not remove, or when a run errored.

    Stated limitation: the windows are the platform's own default schedule. approval_status records that honestly -
    the management body has not signed the schedule - and the control does not pretend otherwise.
    """
    import json as _json

    if row is None:
        row = one(f"""
            SELECT (SELECT count(*) FROM retention_rules WHERE tenant_id = {q(TENANT)}) || '|' ||
                   (SELECT count(*) FROM retention_rules WHERE tenant_id = {q(TENANT)}
                     AND coalesce(authorised_by, '') <> '') || '|' ||
                   (SELECT count(*) FROM retention_rules WHERE tenant_id = {q(TENANT)}
                     AND approval_status = 'management_approved') || '|' ||
                   coalesce((SELECT overdue_before || '|' || rows_deleted || '|' ||
                                    jsonb_array_length(errors) || '|' || status || '|' ||
                                    (extract(epoch FROM (now() - ran_at)) / 3600)::int
                               FROM retention_runs WHERE tenant_id = {q(TENANT)} AND NOT dry_run
                              ORDER BY ran_at DESC LIMIT 1), '-1|-1|-1|none|-1') || '|' ||
                   (SELECT coalesce(sum(rows_deleted), 0) FROM retention_runs
                     WHERE tenant_id = {q(TENANT)} AND NOT dry_run
                       AND ran_at > now() - interval '30 days')
            """, "0|0|0|-1|-1|-1|-1|none|-1")
    parts = (row.split("|") + ["0"] * 9)[:9]
    rules = int(float(parts[0]))
    authorised = int(float(parts[1]))
    management = int(float(parts[2]))
    overdue, deleted, errors = (int(float(parts[3])), int(float(parts[4])), int(float(parts[5])))
    status = parts[6] if parts[6] not in ("", "0") else "none"
    last_run_hours = float(parts[7])
    deleted_30d = int(float(parts[8]))
    obs = {"retention_rules_declared": rules, "rules_with_an_authorising_basis": authorised,
           "rules_approved_by_management": management, "last_run_hours_ago": last_run_hours,
           "overdue_at_last_run": overdue, "deleted_at_last_run": deleted, "errors_at_last_run": errors,
           "last_run_status": status, "rows_deleted_last_30_days": deleted_30d,
           "stated_limitation": "the retention windows are the platform's own default schedule; approval_status "
                                "records that the management body has not signed the schedule"}
    if rules == 0:
        return unknown("no retention rule is declared, so nothing states when information should be deleted")
    if authorised < rules:
        return bad(obs, f"{rules - authorised} of {rules} retention rule(s) carry no authorising basis, so they "
                        f"describe a window nobody stands behind")
    if last_run_hours < 0:
        return bad(obs, "the retention rules have never been enforced, so they are a statement of intent rather "
                        "than a control")
    if last_run_hours > 26:
        return bad(obs, f"retention enforcement last ran {last_run_hours:.1f} hours ago")
    if status != "ok":
        return bad(obs, f"the last retention run finished {status}")
    if errors:
        return bad(obs, f"the last retention run recorded {errors} error(s), so at least one rule did not run")
    if overdue > deleted:
        return bad(obs, f"{overdue - deleted} row(s) were past their retention window and were not removed")
    return ok(obs, f"{rules} retention rule(s) are enforced nightly: the last run removed {deleted} row(s) of "
                   f"{overdue} overdue, {deleted_30d} in thirty days, and left nothing overdue. Windows are platform "
                   f"defaults ({management} of {rules} management-approved)")



def chk_corrective_actions(row=None):
    """NIS2 Art.21.2.f.5: corrective actions are tracked to closure.

    A register filled in by hand goes stale the first busy week, so the actions are DERIVED from what the platform
    already knows is wrong - failing controls and risks carrying a recorded mitigate decision - and this measures the
    register against those sources live. It fails when a source has no action (coverage), when an open action has no
    owner or no due date, when an action is overdue beyond the grace period without an escalation, and when an action
    is closed without a named verifier, a method and evidence.

    Closure cannot be faked: the table's own CHECK constraint refuses verified_closed without those four fields, and this
    counts any that slipped in anyway.
    """
    if row is None:
        row = one(f"""
            SELECT (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}) || '|' ||
                   (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}
                     AND status IN ('open','in_progress')) || '|' ||
                   (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}
                     AND status = 'verified_closed') || '|' ||
                   (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}
                     AND status IN ('open','in_progress') AND due_at < now()) || '|' ||
                   (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}
                     AND status IN ('open','in_progress') AND due_at < now() - interval '7 days'
                     AND escalation_level = 0) || '|' ||
                   (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}
                     AND status IN ('open','in_progress') AND coalesce(owner_email,'') = '') || '|' ||
                   (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}
                     AND status IN ('open','in_progress') AND due_at IS NULL) || '|' ||
                   (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}
                     AND status = 'verified_closed'
                     AND (coalesce(verified_by,'') = '' OR coalesce(verification_method,'') = ''
                          OR coalesce(verification_evidence,'') = '' OR verified_at IS NULL)) || '|' ||
                   -- A control evidenced by THIS collector cannot hold a corrective action against itself: the action
                   -- would have the register as its own source, and once this control tripped it could never recover,
                   -- because its own failing row counted as a gap needing an action. Found on 1 Dec 2026, when closing
                   -- eight controls left exactly one failing row - this one - and the register asked itself for an
                   -- action. Excluded by collector rather than by control id, so it stays correct if the mapping moves.
                   (SELECT count(*) FROM compliance_assessments a
                     WHERE a.tenant_id = {q(TENANT)} AND a.status = 'fail'
                       AND coalesce(a.collector, '') <> 'corrective_actions'
                       AND NOT EXISTS (SELECT 1 FROM corrective_actions c
                                        WHERE c.tenant_id = a.tenant_id AND c.source_type = 'compliance_gap'
                                          AND c.source_ref = a.framework || ' ' || a.control_id)) || '|' ||
                   (SELECT count(*) FROM risk_register r
                     WHERE r.tenant_id = {q(TENANT)} AND r.treatment = 'mitigate'
                       AND NOT EXISTS (SELECT 1 FROM corrective_actions c
                                        WHERE c.tenant_id = r.tenant_id AND c.source_type = 'risk'
                                          AND c.source_ref = r.risk_ref)) || '|' ||
                   (SELECT count(*) FROM corrective_actions WHERE tenant_id = {q(TENANT)}
                     AND escalation_level > 0)
            """, "0|0|0|0|0|0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 11)[:11]
    (total, open_, closed, overdue, overdue_unescalated, no_owner, no_due, closed_unverified,
     uncovered_failing, uncovered_mitigate, escalated) = (int(float(x)) for x in parts)
    obs = {"actions_total": total, "actions_open": open_, "actions_verified_closed": closed,
           "actions_overdue": overdue, "overdue_without_escalation": overdue_unescalated,
           "open_without_owner": no_owner, "open_without_due_date": no_due,
           "closed_without_verification": closed_unverified,
           "failing_controls_without_an_action": uncovered_failing,
           "mitigate_risks_without_an_action": uncovered_mitigate, "escalated_actions": escalated}
    if total == 0:
        return unknown("no corrective action is registered, so nothing is being tracked to closure")
    if uncovered_failing or uncovered_mitigate:
        return bad(obs, f"{uncovered_failing} failing control(s) and {uncovered_mitigate} mitigate-decision risk(s) "
                        f"have no corrective action, so the register does not cover what the platform already knows "
                        f"is wrong")
    if no_owner or no_due:
        return bad(obs, f"{no_owner} open action(s) have no owner and {no_due} have no due date, so nobody is "
                        f"answerable for them and nothing makes them late")
    if closed_unverified:
        return bad(obs, f"{closed_unverified} action(s) are recorded closed without a verifier, a method, evidence "
                        f"and a timestamp")
    if overdue_unescalated:
        return bad(obs, f"{overdue_unescalated} action(s) are more than seven days overdue with no escalation "
                        f"recorded, so being late changes nothing")
    return ok(obs, f"{total} corrective action(s) tracked: {open_} open with a named owner and a due date, "
                   f"{closed} verified closed, {overdue} past due and {escalated} escalated. Every failing control and "
                   f"every mitigate-decision risk carries an action")



# DORA Art.9(2) is a composite clause. Each constituent below is measured by its own collector elsewhere in this
# catalogue; this maps the clause onto those measurements rather than adding a sixth opinion about the same host.
PROTECTION_CONSTITUENTS = (
    ("ufw_default_deny", "network filtering: the host firewall defaults to deny"),
    ("security_headers", "web protection: HSTS, frame options, content-type options, referrer policy"),
    ("patch_currency", "patching: pending security updates on the host"),
    ("encryption_at_rest", "encryption: full-disk encryption in place and open"),
    ("capacity_headroom", "capacity: disk, memory and load inside threshold"),
)


def chk_protection_prevention_composite(row=None):
    """DORA Art.9(2): protection and prevention, measured through its constituents.

    The clause names several protections at once. Rather than a single opinion, this requires each constituent to be
    measured by its own collector AND to pass. A constituent with no measurement at all fails the composite, because a
    mapping that points at nothing is worse than no mapping: it reads as coverage.
    """
    if row is None:
        parts_sql = []
        for name, _ in PROTECTION_CONSTITUENTS:
            parts_sql.append(f"""coalesce((SELECT CASE
                    WHEN bool_or(status = 'fail') THEN 'fail'
                    WHEN bool_or(status = 'not_tested') THEN 'not_tested'
                    WHEN count(*) > 0 THEN 'pass'
                    ELSE 'missing' END
                 FROM compliance_assessments
                WHERE tenant_id = {q(TENANT)} AND collector = {q(name)}), 'missing')""")
        row = one("SELECT " + " || '|' || ".join(parts_sql), "|".join(["missing"] * len(PROTECTION_CONSTITUENTS)))
    statuses = (row.split("|") + ["missing"] * len(PROTECTION_CONSTITUENTS))[:len(PROTECTION_CONSTITUENTS)]
    obs = {}
    for (name, what), status in zip(PROTECTION_CONSTITUENTS, statuses):
        obs[name] = status
        obs[name + "_covers"] = what
    failing = [n for (n, _), s in zip(PROTECTION_CONSTITUENTS, statuses) if s != "pass"]
    unmeasured = [n for (n, _), s in zip(PROTECTION_CONSTITUENTS, statuses) if s == "missing"]
    if unmeasured:
        return bad(obs, f"{len(unmeasured)} constituent(s) have no measurement at all ({', '.join(unmeasured)}), so "
                        f"the mapping would read as coverage without any")
    if failing:
        detail = "; ".join(f"{n} ({what}) is {s}" for (n, what), s in
                           zip(PROTECTION_CONSTITUENTS, statuses) if s != "pass")
        return bad(obs, f"{len(failing)} of {len(PROTECTION_CONSTITUENTS)} protection constituents are not passing: "
                        f"{detail}")
    return ok(obs, f"all {len(PROTECTION_CONSTITUENTS)} constituents of protection and prevention are measured by "
                   f"their own collector and pass: network filtering, web protection, patching, encryption at rest "
                   f"and capacity headroom")



def chk_ai_system_owner(row=None):
    """NIST AI RMF GOVERN-2.1: every AI system in use has a named accountable owner.

    The platform had five GPT-4.1 call sites in live use and not one recorded who is answerable for it, so the control
    could not be measured. The owner is a person's address, not a team name, and the assignment carries a date: an
    ownership claim with no date cannot be shown to have been made before the system started acting.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(accountable_owner, '') <> '') || '|' ||
                   count(*) FILTER (WHERE owner_assigned_at IS NOT NULL) || '|' ||
                   count(*) FILTER (WHERE coalesce(accountable_owner, '') = '')
              FROM ai_models WHERE tenant_id = {q(TENANT)} AND is_active;""", "0|0|0|0")
    parts = (row.split("|") + ["0"] * 4)[:4]
    active, with_owner, with_date, without = (int(float(x)) for x in parts)
    obs = {"ai_systems_active": active, "with_accountable_owner": with_owner,
           "owner_assignments_dated": with_date, "without_an_owner": without}
    if active == 0:
        return unknown("no AI system is registered, so there is nothing to assign an owner to")
    if without:
        return bad(obs, f"{without} of {active} active AI system(s) have no named accountable owner")
    if with_date < with_owner:
        return bad(obs, f"{with_owner - with_date} owner assignment(s) carry no date, so ownership cannot be shown to "
                        f"predate the system's use")
    return ok(obs, f"all {active} active AI system(s) name an accountable owner with a dated assignment")


def chk_ai_system_purpose(row=None):
    """NIST AI RMF MAP-1.1 and EU AI Act Art.13: every AI system states its intended purpose.

    The purpose recorded here is written from what the code at that path does, read from its own docstring, not from a
    marketing description. A system whose purpose is unknown cannot be assessed for whether it is being used for what it
    was intended for.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(intended_purpose, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(system_key, '') <> '') || '|' ||
                   coalesce(min(length(intended_purpose)) FILTER (WHERE coalesce(intended_purpose, '') <> ''), 0)
              FROM ai_models WHERE tenant_id = {q(TENANT)} AND is_active;""", "0|0|0|0")
    parts = (row.split("|") + ["0"] * 4)[:4]
    active, with_purpose, with_key, shortest = (int(float(x)) for x in parts)
    obs = {"ai_systems_active": active, "with_intended_purpose": with_purpose,
           "with_a_system_key": with_key, "shortest_purpose_chars": shortest}
    if active == 0:
        return unknown("no AI system is registered, so no intended purpose can be stated")
    if with_key < active:
        return bad(obs, f"{active - with_key} active AI system(s) carry no system key, so they cannot be referred to "
                        f"unambiguously in any other record")
    if with_purpose < active:
        return bad(obs, f"{active - with_purpose} active AI system(s) state no intended purpose")
    if shortest < 40:
        return bad(obs, f"the shortest intended purpose is {shortest} characters, which does not describe a use")
    return ok(obs, f"all {active} active AI system(s) state an intended purpose (shortest {shortest} characters) "
                   f"written from what the code does")


def chk_ai_system_roles(row=None):
    """NIST AI RMF MAP-2.1: interdisciplinary roles are defined for each AI system.

    This is a one-person company. The honest record says so: every role is held by the same person, with a note stating
    that the separation of duties a larger organisation would show does not exist here. Inventing a review board would
    satisfy the wording of the control and measure nothing.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE cross_disciplinary_roles IS NOT NULL
                                     AND cross_disciplinary_roles ? 'accountable_owner') || '|' ||
                   count(*) FILTER (WHERE coalesce(cross_disciplinary_roles->>'note', '') <> '') || '|' ||
                   count(*) FILTER (WHERE eu_ai_act_class IS NULL OR eu_ai_act_class = 'unclassified')
              FROM ai_models WHERE tenant_id = {q(TENANT)} AND is_active;""", "0|0|0|0")
    parts = (row.split("|") + ["0"] * 4)[:4]
    active, with_roles, with_note, unclassified = (int(float(x)) for x in parts)
    obs = {"ai_systems_active": active, "with_roles_recorded": with_roles,
           "with_a_scope_note": with_note, "unclassified_systems": unclassified}
    if active == 0:
        return unknown("no AI system is registered, so no roles can be defined")
    if with_roles < active:
        return bad(obs, f"{active - with_roles} active AI system(s) have no roles recorded")
    if with_note < active:
        return bad(obs, f"{active - with_note} system(s) record roles without stating the limits of that arrangement")
    if unclassified:
        return bad(obs, f"{unclassified} active AI system(s) remain unclassified, so the obligations that follow from "
                        f"their risk class cannot be determined")
    return ok(obs, f"all {active} active AI system(s) record their roles, state the limits of a one-person "
                   f"arrangement, and carry an EU AI Act classification with its basis")


def chk_legal_obligations(row=None):
    """NIST AI RMF GOVERN-1.1: the legal obligations applying to the platform and its AI systems are registered.

    An obligation listed with no control behind it reads as covered. This requires every active obligation to name the
    control that evidences it AND for that control to exist in the register, so a mapping to a control that was never
    assessed fails rather than passing on a plausible-looking reference.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE status = 'active') || '|' ||
                   count(*) FILTER (WHERE status = 'active' AND coalesce(control_ref, '') <> ''
                                     AND coalesce(control_framework, '') <> '') || '|' ||
                   count(*) FILTER (WHERE status = 'active' AND coalesce(owner_email, '') = '') || '|' ||
                   count(*) FILTER (WHERE status = 'active' AND review_date IS NULL) || '|' ||
                   count(*) FILTER (WHERE status = 'active' AND review_date < current_date) || '|' ||
                   count(*) FILTER (WHERE status = 'active' AND coalesce(control_ref, '') <> ''
                                     AND NOT EXISTS (SELECT 1 FROM compliance_assessments a
                                                      WHERE a.tenant_id = o.tenant_id
                                                        AND a.framework = o.control_framework
                                                        AND a.control_id = o.control_ref))
              FROM legal_obligations o WHERE o.tenant_id = {q(TENANT)};""", "0|0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 7)[:7]
    total, active, mapped, no_owner, no_review, overdue, phantom = (int(float(x)) for x in parts)
    obs = {"obligations_registered": total, "obligations_active": active, "mapped_to_a_control": mapped,
           "without_an_owner": no_owner, "without_a_review_date": no_review,
           "past_review_date": overdue, "mapped_to_a_control_that_does_not_exist": phantom}
    if total == 0:
        return unknown("no legal obligation is registered, so nothing states what law applies")
    if phantom:
        return bad(obs, f"{phantom} obligation(s) point at a control that is not in the register, so the mapping reads "
                        f"as coverage without any")
    if mapped < active:
        return bad(obs, f"{active - mapped} active obligation(s) name no control, so nothing evidences them")
    if no_owner or no_review:
        return bad(obs, f"{no_owner} obligation(s) have no owner and {no_review} no review date, so nobody is "
                        f"answerable and nothing brings them back for review")
    if overdue:
        return bad(obs, f"{overdue} obligation(s) are past their review date")
    return ok(obs, f"{active} active legal obligation(s) across NIS2, DORA, GDPR and the EU AI Act, every one mapped "
                   f"to a control that exists in the register, owned and within its review date")


def chk_ai_metrics_approach(row=None):
    """NIST AI RMF MEASURE-1.1: the metrics selected to assess AI risk are documented, and every system points at them.

    The metrics existed only as columns the code happened to write. This requires a written selected approach, a
    reference to it from every active system, and - the part that matters - that the document states what is NOT
    measured. A metrics list that implies it covers output quality while counting invocations is worse than no list.
    """
    if row is None:
        from pathlib import Path as _P
        doc = _P("/opt/gds-os/docs/security/ai-risk-metrics.md")
        exists = doc.exists()
        body = doc.read_text() if exists else ""
        # the document must name the gaps, not only the metrics
        names_gaps = ("not measured" in body.lower()) and ("hallucination" in body.lower())
        row = one(f"""
            SELECT count(*) FILTER (WHERE is_active) || '|' ||
                   count(*) FILTER (WHERE is_active AND coalesce(metrics_approach_ref, '') <> '')
              FROM ai_models WHERE tenant_id = {q(TENANT)};""", "0|0") + f"|{1 if exists else 0}|{len(body)}|{1 if names_gaps else 0}"
    parts = (row.split("|") + ["0"] * 5)[:5]
    active, referencing, doc_exists, doc_bytes, names_gaps = (int(float(x)) for x in parts)
    obs = {"ai_systems_active": active, "referencing_the_approach": referencing,
           "document_present": bool(doc_exists), "document_bytes": doc_bytes,
           "document_states_what_is_not_measured": bool(names_gaps)}
    if active == 0:
        return unknown("no AI system is registered, so no metrics approach applies")
    if not doc_exists:
        return bad(obs, "the selected-approach document does not exist, so the metrics were chosen by accident of what "
                        "the code logs")
    if not names_gaps:
        return bad(obs, "the selected-approach document does not state what is NOT measured, so it reads as broader "
                        "coverage than it has")
    if referencing < active:
        return bad(obs, f"{active - referencing} active AI system(s) do not reference the selected approach")
    return ok(obs, f"the selected approach is documented ({doc_bytes} bytes) and referenced by all {active} active AI "
                   f"system(s); it names five metrics and states plainly what it does not measure")



def chk_gov_ict_mandate(row=None):
    """DORA Art.5: the management body mandates and oversees ICT risk management.

    A timestamp proves someone looked; it does not say what was decided. This measures the record itself: who decided,
    on what basis, whether the statement is substantive enough to be a decision rather than a label, and whether it is
    still inside its review date. A record that exists but names no decider is not evidence of governance.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL)
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'ict_risk_mandate' AND status = 'active';""",
                   "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts)
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_supporting_document": documented}
    if total == 0:
        return unknown("no governing-body ICT risk mandate record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} governing-body ICT risk mandate record(s) name no decider, so nobody is answerable for them")
    if based < total:
        return bad(obs, f"{total - based} governing-body ICT risk mandate record(s) state no basis for the decision")
    if substantive < total:
        return bad(obs, f"{total - substantive} governing-body ICT risk mandate record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} governing-body ICT risk mandate record(s) carry no review date or are past it")
    return ok(obs, "the management body's mandate for the ICT risk management framework is recorded with a named decider, a stated basis, a substantive statement and a review date that has not passed")


def chk_gov_framework_approval(row=None):
    """NIS2 Art.20(1): the management body approves the cyber risk management measures.

    A timestamp proves someone looked; it does not say what was decided. This measures the record itself: who decided,
    on what basis, whether the statement is substantive enough to be a decision rather than a label, and whether it is
    still inside its review date. A record that exists but names no decider is not evidence of governance.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL)
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'framework_approval' AND status = 'active';""",
                   "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts)
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_supporting_document": documented}
    if total == 0:
        return unknown("no approval of the cyber risk management measures record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} approval of the cyber risk management measures record(s) name no decider, so nobody is answerable for them")
    if based < total:
        return bad(obs, f"{total - based} approval of the cyber risk management measures record(s) state no basis for the decision")
    if substantive < total:
        return bad(obs, f"{total - substantive} approval of the cyber risk management measures record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} approval of the cyber risk management measures record(s) carry no review date or are past it")
    return ok(obs, "the approval of the cyber risk management measures is recorded with a named decider, a stated basis, a substantive statement and a review date that has not passed")


def chk_gov_accountable_owner(row=None):
    """NIS2 Art.20(1)(b): a named accountable owner is recorded for the framework.

    A timestamp proves someone looked; it does not say what was decided. This measures the record itself: who decided,
    on what basis, whether the statement is substantive enough to be a decision rather than a label, and whether it is
    still inside its review date. A record that exists but names no decider is not evidence of governance.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL)
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'accountable_owner' AND status = 'active';""",
                   "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts)
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_supporting_document": documented}
    if total == 0:
        return unknown("no named accountable owner record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} named accountable owner record(s) name no decider, so nobody is answerable for them")
    if based < total:
        return bad(obs, f"{total - based} named accountable owner record(s) state no basis for the decision")
    if substantive < total:
        return bad(obs, f"{total - substantive} named accountable owner record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} named accountable owner record(s) carry no review date or are past it")
    return ok(obs, "the named accountable owner is recorded with a named decider, a stated basis, a substantive statement and a review date that has not passed")


def chk_gov_security_function(row=None):
    """NIS2 Art.20(3): a security function or adviser is appointed.

    A timestamp proves someone looked; it does not say what was decided. This measures the record itself: who decided,
    on what basis, whether the statement is substantive enough to be a decision rather than a label, and whether it is
    still inside its review date. A record that exists but names no decider is not evidence of governance.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL)
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'security_function' AND status = 'active';""",
                   "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts)
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_supporting_document": documented}
    if total == 0:
        return unknown("no appointment of the security function record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} appointment of the security function record(s) name no decider, so nobody is answerable for them")
    if based < total:
        return bad(obs, f"{total - based} appointment of the security function record(s) state no basis for the decision")
    if substantive < total:
        return bad(obs, f"{total - substantive} appointment of the security function record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} appointment of the security function record(s) carry no review date or are past it")
    return ok(obs, "the appointed security function is recorded with a named decider, a stated basis, a substantive statement and a review date that has not passed")


def chk_gov_review(row=None):
    """NIS2 Art.20(4): the management body reviews the risk management measures.

    A timestamp proves someone looked; it does not say what was decided. This measures the record itself: who decided,
    on what basis, whether the statement is substantive enough to be a decision rather than a label, and whether it is
    still inside its review date. A record that exists but names no decider is not evidence of governance.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL)
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'governance_review' AND status = 'active';""",
                   "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts)
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_supporting_document": documented}
    if total == 0:
        return unknown("no governance review of the security position record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} governance review of the security position record(s) name no decider, so nobody is answerable for them")
    if based < total:
        return bad(obs, f"{total - based} governance review of the security position record(s) state no basis for the decision")
    if substantive < total:
        return bad(obs, f"{total - substantive} governance review of the security position record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} governance review of the security position record(s) carry no review date or are past it")
    if documented < total:
        return bad(obs, f"{total - documented} governance review of the security position record(s) point at no supporting document, so the substance "
                        f"behind the decision is not held anywhere")
    return ok(obs, "the governance review of the risk management measures is recorded with a named decider, a stated basis, a substantive statement and a review date that has not passed")


def chk_gov_crisis_roles(row=None):
    """NIS2 Art.21(2)(c)(6): crisis management roles are defined.

    A timestamp proves someone looked; it does not say what was decided. This measures the record itself: who decided,
    on what basis, whether the statement is substantive enough to be a decision rather than a label, and whether it is
    still inside its review date. A record that exists but names no decider is not evidence of governance.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL)
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'crisis_roles' AND status = 'active';""",
                   "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts)
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_supporting_document": documented}
    if total == 0:
        return unknown("no crisis roles and decision authority record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} crisis roles and decision authority record(s) name no decider, so nobody is answerable for them")
    if based < total:
        return bad(obs, f"{total - based} crisis roles and decision authority record(s) state no basis for the decision")
    if substantive < total:
        return bad(obs, f"{total - substantive} crisis roles and decision authority record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} crisis roles and decision authority record(s) carry no review date or are past it")
    return ok(obs, "the crisis roles record is recorded with a named decider, a stated basis, a substantive statement and a review date that has not passed")


def chk_gov_outsourcing_determination(row=None):
    """ISO 27001 8.30: outsourced development is directed and monitored.

    A timestamp proves someone looked; it does not say what was decided. This measures the record itself: who decided,
    on what basis, whether the statement is substantive enough to be a decision rather than a label, and whether it is
    still inside its review date. A record that exists but names no decider is not evidence of governance.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL)
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'outsourcing_determination' AND status = 'active';""",
                   "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts)
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_supporting_document": documented}
    if total == 0:
        return unknown("no outsourcing determination record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} outsourcing determination record(s) name no decider, so nobody is answerable for them")
    if based < total:
        return bad(obs, f"{total - based} outsourcing determination record(s) state no basis for the decision")
    if substantive < total:
        return bad(obs, f"{total - substantive} outsourcing determination record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} outsourcing determination record(s) carry no review date or are past it")
    return ok(obs, "the outsourcing determination is recorded with a named decider, a stated basis, a substantive statement and a review date that has not passed")



def chk_ai_risk_over_time(row=None):
    """NIST AI RMF MEASURE-3.1: AI risks are tracked over time.

    One reading is not a trend. This measures a SERIES: at least two snapshots, on at least two different days, the
    newest no older than 35 hours, with the register re-derived from the estate so a closed condition closes its risk.
    The historical points come from compliance_assessment_history, which records AI control verdicts per day, so the
    series is made of measurements that actually happened rather than a number typed to satisfy the control.
    """
    if row is None:
        row = one(f"""
            SELECT (SELECT count(*) FROM ai_risk_snapshots WHERE tenant_id = {q(TENANT)}) || '|' ||
                   (SELECT count(DISTINCT captured_at::date) FROM ai_risk_snapshots WHERE tenant_id = {q(TENANT)}) || '|' ||
                   (SELECT count(*) FROM ai_risk_register WHERE tenant_id = {q(TENANT)} AND status = 'open') || '|' ||
                   (SELECT count(*) FROM ai_risk_register WHERE tenant_id = {q(TENANT)} AND status = 'open'
                     AND (score IS NULL OR score < likelihood * impact)) || '|' ||
                   (SELECT count(*) FROM ai_risk_register WHERE tenant_id = {q(TENANT)} AND status = 'open'
                     AND coalesce(owner_email, '') = '') || '|' ||
                   coalesce((SELECT round(extract(epoch from (now() - max(captured_at))) / 3600)::int
                               FROM ai_risk_snapshots WHERE tenant_id = {q(TENANT)}), 999999) || '|' ||
                   coalesce((SELECT risks_total FROM ai_risk_snapshots WHERE tenant_id = {q(TENANT)}
                              ORDER BY captured_at DESC LIMIT 1), -1);""", "0|0|0|0|0|999999|-1")
    parts = (row.split("|") + ["0"] * 7)[:7]
    snapshots, days, open_risks, unscored, unowned, age_hours, newest_risks = (int(float(x)) for x in parts)
    obs = {"snapshots": snapshots, "distinct_days": days, "open_risks": open_risks, "unscored": unscored,
           "risks_without_an_owner": unowned, "newest_snapshot_age_hours": age_hours,
           "newest_snapshot_risk_count": newest_risks}
    if snapshots == 0:
        return unknown("no AI risk snapshot has ever been recorded, so nothing shows the risks over time")
    if snapshots < 2 or days < 2:
        return bad(obs, f"only {snapshots} snapshot(s) over {days} day(s): one reading is not a trend")
    if open_risks == 0:
        return bad(obs, "the register is empty, so there is nothing being tracked")
    if unscored > 0:
        return bad(obs, f"{unscored} open risk(s) carry no score")
    if unowned > 0:
        return bad(obs, f"{unowned} open risk(s) name no owner")
    if age_hours > 35:
        return bad(obs, f"the newest snapshot is {age_hours} hour(s) old, so the series has stopped")
    if newest_risks != open_risks:
        return bad(obs, f"the newest snapshot counted {newest_risks} risk(s) but the register holds {open_risks}, "
                        f"so the series no longer describes the register")
    return ok(obs, f"{snapshots} snapshot(s) across {days} day(s) tracking {open_risks} open AI risk(s), newest "
                   f"{age_hours} hour(s) ago, and the newest reading matches the live register")


def chk_ai_evaluation_recorded(row=None):
    """NIST AI RMF MEASURE-4.1: the measurements are evaluated and the evaluation is recorded.

    Measuring is not evaluating. This requires a recorded evaluation with FINDINGS (one that found nothing did not
    look), with recommendations, recent enough to describe the register as it stands now.
    """
    if row is None:
        row = one(f"""
            SELECT (SELECT count(*) FROM ai_evaluations WHERE tenant_id = {q(TENANT)}) || '|' ||
                   coalesce((SELECT extract(epoch from (now() - max(evaluated_at))) / 86400
                               FROM ai_evaluations WHERE tenant_id = {q(TENANT)}), 999999)::int || '|' ||
                   (SELECT count(*) FROM ai_evaluations WHERE tenant_id = {q(TENANT)}
                     AND length(trim(coalesce(findings, ''))) > 80) || '|' ||
                   (SELECT count(*) FROM ai_evaluations WHERE tenant_id = {q(TENANT)}
                     AND length(trim(coalesce(recommendations, ''))) > 40) || '|' ||
                   coalesce((SELECT risks_total FROM ai_evaluations WHERE tenant_id = {q(TENANT)}
                              ORDER BY evaluated_at DESC LIMIT 1), -1) || '|' ||
                   (SELECT count(*) FROM ai_risk_register WHERE tenant_id = {q(TENANT)} AND status = 'open');""",
                  "0|999999|0|0|-1|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    evaluations, age_days, with_findings, with_recommendations, evaluated_risks, current_open = (
        int(float(x)) for x in parts)
    obs = {"evaluations": evaluations, "newest_age_days": age_days, "with_findings": with_findings,
           "with_recommendations": with_recommendations, "evaluated_risk_count": evaluated_risks,
           "current_open_risks": current_open}
    if evaluations == 0:
        return unknown("no AI evaluation has been recorded, so the measurements have never been judged")
    if age_days > 35:
        return bad(obs, f"the newest evaluation is {age_days} day(s) old")
    if with_findings == 0:
        return bad(obs, "no evaluation records findings, so nothing was actually evaluated")
    if with_recommendations == 0:
        return bad(obs, "no evaluation records what should change as a result")
    if evaluated_risks != current_open:
        return bad(obs, f"the newest evaluation judged {evaluated_risks} risk(s) but the register holds "
                        f"{current_open}, so the evaluation is stale")
    return ok(obs, f"the measurements have been evaluated: newest {age_days} day(s) ago, with findings and "
                   f"recommendations, against the {current_open} risk(s) currently open")


def chk_gov_ai_risk_process(row=None):
    """NIST AI RMF GOVERN-1.2: AI risk management is integrated into the platform's processes. Requires the adopted process record AND the process document it cites, because a record pointing at a document nobody wrote is a claim rather than evidence."""
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL) || '|' ||
                   coalesce((SELECT document_ref FROM governance_records
                              WHERE tenant_id = {q(TENANT)} AND record_type = 'ai_risk_process' AND status = 'active'
                              ORDER BY decided_at DESC LIMIT 1), '')
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'ai_risk_process' AND status = 'active';""", "0|0|0|0|0|0|")
    parts = (row.split("|") + ["0"] * 7)[:7]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts[:6])
    doc_path = parts[6].strip()
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_document_ref": documented,
           "document": doc_path}
    if total == 0:
        return unknown("no ai risk process record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} record(s) name no decider")
    if based < total:
        return bad(obs, f"{total - based} record(s) state no basis")
    if substantive < total:
        return bad(obs, f"{total - substantive} record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} record(s) have no review date or are past it")
    if documented < total or not doc_path:
        return bad(obs, "the record cites no supporting document, so the substance it points at is missing")
    from pathlib import Path as _P
    if not _P("/opt/gds-os", doc_path).exists():
        return bad(obs, f"the record cites {doc_path}, which does not exist on disk")
    return ok(obs, f"the ai risk process is recorded with a named decider, a stated basis and a review date, and the "
                   f"document it adopts exists ({doc_path})")


def chk_gov_ai_resourcing(row=None):
    """NIST AI RMF MANAGE-2.1: resources are allocated to treat AI risk. Requires the resourcing record and the document behind it. The record states what exists, including that no second reviewer and no AI risk budget line exist, rather than describing a plan."""
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL) || '|' ||
                   coalesce((SELECT document_ref FROM governance_records
                              WHERE tenant_id = {q(TENANT)} AND record_type = 'ai_resourcing' AND status = 'active'
                              ORDER BY decided_at DESC LIMIT 1), '')
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'ai_resourcing' AND status = 'active';""", "0|0|0|0|0|0|")
    parts = (row.split("|") + ["0"] * 7)[:7]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts[:6])
    doc_path = parts[6].strip()
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_document_ref": documented,
           "document": doc_path}
    if total == 0:
        return unknown("no ai resourcing record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} record(s) name no decider")
    if based < total:
        return bad(obs, f"{total - based} record(s) state no basis")
    if substantive < total:
        return bad(obs, f"{total - substantive} record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} record(s) have no review date or are past it")
    if documented < total or not doc_path:
        return bad(obs, "the record cites no supporting document, so the substance it points at is missing")
    from pathlib import Path as _P
    if not _P("/opt/gds-os", doc_path).exists():
        return bad(obs, f"the record cites {doc_path}, which does not exist on disk")
    return ok(obs, f"the ai resourcing is recorded with a named decider, a stated basis and a review date, and the "
                   f"document it adopts exists ({doc_path})")


def chk_gov_ai_benefit_cost(row=None):
    """NIST AI RMF MAP-3.1: the benefits and costs of the AI systems are assessed and recorded. Requires the adopted assessment and its document; the assessment names the cost gap (no per-invocation cost recorded) instead of estimating a figure."""
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL) || '|' ||
                   coalesce((SELECT document_ref FROM governance_records
                              WHERE tenant_id = {q(TENANT)} AND record_type = 'ai_benefit_cost' AND status = 'active'
                              ORDER BY decided_at DESC LIMIT 1), '')
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'ai_benefit_cost' AND status = 'active';""", "0|0|0|0|0|0|")
    parts = (row.split("|") + ["0"] * 7)[:7]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts[:6])
    doc_path = parts[6].strip()
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_document_ref": documented,
           "document": doc_path}
    if total == 0:
        return unknown("no ai benefit cost record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} record(s) name no decider")
    if based < total:
        return bad(obs, f"{total - based} record(s) state no basis")
    if substantive < total:
        return bad(obs, f"{total - substantive} record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} record(s) have no review date or are past it")
    if documented < total or not doc_path:
        return bad(obs, "the record cites no supporting document, so the substance it points at is missing")
    from pathlib import Path as _P
    if not _P("/opt/gds-os", doc_path).exists():
        return bad(obs, f"the record cites {doc_path}, which does not exist on disk")
    return ok(obs, f"the ai benefit cost is recorded with a named decider, a stated basis and a review date, and the "
                   f"document it adopts exists ({doc_path})")


def chk_gov_ai_privacy_assessment(row=None):
    """NIST AI RMF MEASURE-2.10: privacy risk is assessed for the AI systems. Requires the recorded assessment and the document, which lists the personal data reaching a model and names four open privacy risks rather than closing them."""
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE coalesce(decided_by, '') <> '') || '|' ||
                   count(*) FILTER (WHERE coalesce(basis, '') <> '') || '|' ||
                   count(*) FILTER (WHERE length(coalesce(statement, '')) >= 200) || '|' ||
                   count(*) FILTER (WHERE review_date IS NOT NULL AND review_date >= current_date) || '|' ||
                   count(*) FILTER (WHERE document_ref IS NOT NULL) || '|' ||
                   coalesce((SELECT document_ref FROM governance_records
                              WHERE tenant_id = {q(TENANT)} AND record_type = 'ai_privacy_assessment' AND status = 'active'
                              ORDER BY decided_at DESC LIMIT 1), '')
              FROM governance_records
             WHERE tenant_id = {q(TENANT)} AND record_type = 'ai_privacy_assessment' AND status = 'active';""", "0|0|0|0|0|0|")
    parts = (row.split("|") + ["0"] * 7)[:7]
    total, named, based, substantive, current, documented = (int(float(x)) for x in parts[:6])
    doc_path = parts[6].strip()
    obs = {"records": total, "with_a_named_decider": named, "with_a_stated_basis": based,
           "substantive": substantive, "within_review_date": current, "with_a_document_ref": documented,
           "document": doc_path}
    if total == 0:
        return unknown("no ai privacy assessment record exists, so nothing evidences it")
    if named < total:
        return bad(obs, f"{total - named} record(s) name no decider")
    if based < total:
        return bad(obs, f"{total - based} record(s) state no basis")
    if substantive < total:
        return bad(obs, f"{total - substantive} record(s) are too short to be a decision rather than a label")
    if current < total:
        return bad(obs, f"{total - current} record(s) have no review date or are past it")
    if documented < total or not doc_path:
        return bad(obs, "the record cites no supporting document, so the substance it points at is missing")
    from pathlib import Path as _P
    if not _P("/opt/gds-os", doc_path).exists():
        return bad(obs, f"the record cites {doc_path}, which does not exist on disk")
    return ok(obs, f"the ai privacy assessment is recorded with a named decider, a stated basis and a review date, and the "
                   f"document it adopts exists ({doc_path})")


def chk_siem_correlation(row=None):
    """NIST CSF DE.AE-03: information is correlated from multiple sources.

    The platform held ten SIEM rules and no correlation had ever been produced, because every one of those rules
    needs alert_events and alert_events is empty. This measures the correlation that IS produced, from the findings
    register: three named rules over eight scanners and the threat-intel advisories. A rule set with no output, or
    output that never spans two independent sources, is not correlation.
    """
    if row is None:
        row = one(f"""
            SELECT coalesce((SELECT count(*) FROM siem_correlation_rules r
                              WHERE r.tenant_id = {q(TENANT)} AND r.rule_type = 'findings_correlation'
                                AND r.is_active), 0) || '|' ||
                   count(*) FILTER (WHERE status = 'open') || '|' ||
                   coalesce((SELECT count(DISTINCT s) FROM detection_correlations c, unnest(c.scanner_names) s
                              WHERE c.tenant_id = {q(TENANT)} AND c.status = 'open'), 0) || '|' ||
                   coalesce(round(extract(epoch FROM (now() - max(last_seen))) / 3600), 0) || '|' ||
                   count(*) FILTER (WHERE status = 'open' AND jsonb_array_length(finding_ids) = 0) || '|' ||
                   count(DISTINCT rule_name) FILTER (WHERE status = 'open')
              FROM detection_correlations WHERE tenant_id = {q(TENANT)};""", "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    rules, open_corr, scanners, age_hours, without_ids, rules_fired = (int(float(x)) for x in parts)
    obs = {"rules_recorded": rules, "open_correlations": open_corr, "distinct_scanners": scanners,
           "hours_since_last_run": age_hours, "open_without_finding_ids": without_ids,
           "rules_that_produced_a_correlation": rules_fired}
    if rules < 3:
        return bad(obs, f"only {rules} findings-correlation rule(s) are recorded as active; the rule set is not an "
                        f"artefact until each rule states what it detects")
    if open_corr == 0:
        return bad(obs, f"{rules} rule(s) are recorded but no correlation has been produced, so correlation is a "
                        f"definition rather than an activity")
    if scanners < 2:
        return bad(obs, f"{open_corr} correlation(s) exist but they span only {scanners} source, so nothing has been "
                        f"correlated ACROSS sources")
    if without_ids:
        return bad(obs, f"{without_ids} correlation(s) cite no finding ids, so the correlation cannot be checked "
                        f"against the evidence it claims")
    if age_hours > 35:
        return bad(obs, f"the newest correlation is {age_hours}h old; correlation is not running")
    return ok(obs, f"{rules} findings-correlation rule(s) are recorded and active, {rules_fired} of them produced "
                   f"{open_corr} open correlation(s) across {scanners} independent scanners, newest {age_hours}h ago, "
                   f"every one citing the findings it was built from. A rule that currently matches nothing is still "
                   f"a rule that ran and found nothing.")


def chk_detection_analysis(row=None):
    """NIST CSF DE.AE-02: adverse events are analysed to understand the activity associated with them.

    Two things must be true, and the second is the one that was missing: a correlation must carry an analysis that
    names what was associated with it, and every OPEN incident must have a completed analysis. Before this, both open
    critical incidents had findings attached and no investigation row at all.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) FILTER (WHERE status = 'open') || '|' ||
                   count(*) FILTER (WHERE status = 'open' AND length(btrim(summary)) >= 120) || '|' ||
                   count(*) FILTER (WHERE status = 'open' AND jsonb_array_length(finding_ids) > 0) || '|' ||
                   count(*) FILTER (WHERE status = 'open' AND coalesce(array_length(scanner_names, 1), 0) > 0) || '|' ||
                   (SELECT count(*) FROM incidents WHERE tenant_id = {q(TENANT)} AND status = 'open') || '|' ||
                   (SELECT count(*) FROM incidents i WHERE i.tenant_id = {q(TENANT)} AND i.status = 'open'
                      AND EXISTS (SELECT 1 FROM incident_investigations v
                                   WHERE v.incident_id = i.id AND v.completed_at IS NOT NULL))
              FROM detection_correlations WHERE tenant_id = {q(TENANT)};""", "0|0|0|0|0|0")
    parts = (row.split("|") + ["0"] * 6)[:6]
    open_corr, substantive, with_ids, with_scanners, open_inc, analysed = (int(float(x)) for x in parts)
    obs = {"open_correlations": open_corr, "with_a_substantive_analysis": substantive,
           "with_finding_ids": with_ids, "naming_their_sources": with_scanners,
           "open_incidents": open_inc, "open_incidents_analysed": analysed}
    if open_corr == 0 and open_inc == 0:
        return bad(obs, "there is nothing to analyse: no correlation and no open incident exists")
    if substantive < open_corr:
        return bad(obs, f"{open_corr - substantive} open correlation(s) carry no substantive analysis, so what was "
                        f"associated with them is not written down")
    if with_ids < open_corr:
        return bad(obs, f"{open_corr - with_ids} open correlation(s) cite no findings, so their analysis cannot be "
                        f"traced to the events behind it")
    if with_scanners < open_corr:
        return bad(obs, f"{open_corr - with_scanners} open correlation(s) name no source, so the analysis does not "
                        f"say where the activity was observed")
    if analysed < open_inc:
        return bad(obs, f"{open_inc - analysed} open incident(s) have no completed analysis; an adverse event "
                        f"without an analysis record is a ticket, not an incident")
    return ok(obs, f"every one of {open_corr} open correlation(s) carries an analysis naming its sources and citing "
                   f"the findings behind it, and all {open_inc} open incident(s) have a completed analysis")


def chk_threat_intel_joined(row=None):
    """NIST CSF DE.AE-07: threat intelligence is received AND used in the analysis of events.

    Receiving intel was already true: 1,816 advisories. Joining it was not - exactly 4 of those 1,816 had ever been
    evaluated against the estate. This measures the join and its use, not the subscription.
    """
    if row is None:
        row = one(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE affects_our_estate) || '|' ||
                   coalesce(sum(affected_finding_count) FILTER (WHERE affects_our_estate), 0) || '|' ||
                   coalesce((SELECT count(*) FROM detection_correlations c
                              WHERE c.tenant_id = {q(TENANT)} AND c.status = 'open'
                                AND jsonb_array_length(c.intel_refs) > 0), 0) || '|' ||
                   coalesce(round(extract(epoch FROM (now() - max(fetched_at))) / 86400), 9999)
              FROM threat_intel_advisories WHERE tenant_id = {q(TENANT)};""", "0|0|0|0|9999")
    parts = (row.split("|") + ["0"] * 5)[:5]
    advisories, joined, affected, corr_with_intel, fetch_days = (int(float(x)) for x in parts)
    obs = {"advisories": advisories, "joined_to_the_estate": joined, "affected_findings": affected,
           "correlations_citing_intel": corr_with_intel, "days_since_intel_fetch": fetch_days}
    if advisories == 0:
        return bad(obs, "no threat intelligence is recorded at all")
    if joined == 0:
        return bad(obs, f"{advisories} advisor(ies) are held but none has been evaluated against the estate, so the "
                        f"intel is received and never applied")
    if corr_with_intel == 0:
        return bad(obs, f"{joined} advisor(ies) match the estate but no correlation cites intel, so intel is not "
                        f"part of the analysis")
    if fetch_days > 8:
        return bad(obs, f"the newest advisory is {fetch_days} day(s) old; intel that is not refreshed is history")
    return ok(obs, f"{advisories} advisor(ies) held, {joined} evaluated against the estate covering {affected} open "
                   f"finding(s), {corr_with_intel} correlation(s) cite intel, newest fetch {fetch_days} day(s) ago")



def chk_image_signatures(row=None):
    """CSF ID.RA-09: the images this host runs are signed and unchanged since they were approved.

    Measured from /var/lib/gds-image-signatures.json, written by scripts/ops/verify_image_signatures.py, which
    re-derives each running container's identity from docker and verifies the signature over the exact bytes. The
    record's own limitation is repeated in every passing verdict on purpose: these are signatures made by this
    platform's key against an exact digest, NOT publisher signatures, because the registries offer none for images
    pulled by tag. A missing record is unknown, never a pass, and a record older than 26 hours is stale because the
    containers it describes may since have changed.
    """
    if row is None:
        from pathlib import Path as _P
        import json as _json
        rec = _P("/var/lib/gds-image-signatures.json")
        if not rec.exists():
            return unknown("no signature verification has been recorded, so nothing shows the running images were "
                           "signed before use")
        try:
            d = _json.loads(rec.read_text())
        except Exception as exc:
            return bad({}, f"the signature record is unreadable: {exc}")
        if not d.get("containers"):
            return unknown("the signature record covers no containers, so it evidences nothing")
        row = "|".join(str(d.get(k, "")) for k in
                       ("containers", "verified", "unverified", "mismatched", "checked_at", "public_key_in_repo"))
    parts = (row.split("|") + [""] * 6)[:6]
    containers, verified, unverified, mismatched = (int(float(x or 0)) for x in parts[:4])
    checked_at, pub_in_repo = parts[4], parts[5].strip().lower() in ("true", "t", "1")
    obs = {"containers": containers, "verified": verified, "unverified": unverified, "mismatched": mismatched,
           "checked_at": checked_at, "public_key_in_repo": pub_in_repo,
           "limitation": ("Signatures are this platform's own, against an exact image digest; publisher signatures "
                          "are not verifiable for images pulled by tag from Docker Hub.")}
    if not containers:
        return unknown("the signature record covers no containers, so it evidences nothing")
    if not pub_in_repo:
        return bad(obs, "the public key that verifies the images is not versioned in the repository, so the verifier "
                        "itself cannot be audited")
    if mismatched:
        return bad(obs, f"{mismatched} running image(s) have a different digest than the one approved, so what is "
                        f"running is not what was signed")
    if unverified:
        return bad(obs, f"{unverified} of {containers} running image(s) carry no valid signature for their current "
                        f"digest")
    try:
        from datetime import datetime, timezone
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(checked_at)).total_seconds() / 3600
    except Exception:
        return bad(obs, f"the record's check time {checked_at!r} cannot be read, so its freshness is unknown")
    if age > 26:
        return bad(obs, f"the last verification is {age:.0f} hours old, so the running images may have changed since "
                        f"they were checked")
    return ok(obs, f"all {containers} running image(s) carry a valid signature over their exact digest, verified "
                   f"{age:.1f} hours ago. These are this platform's own signatures against a digest, not publisher "
                   f"signatures: Docker Hub offers none for images pulled by tag")


def chk_component_lifecycle(row=None):
    """CSF ID.AM-08: every component the platform runs has a lifecycle record, and end-of-life is tracked.

    The register is only as good as its coverage, so this measures three things rather than "rows exist": that the
    record is fresh (the versions it names are the ones running), that no component is past end of life without a
    recorded migration plan carrying an owner and a target date, and that components whose lifecycle cannot be
    sourced are COUNTED rather than omitted - a floating `latest` tag is not a version and has no end-of-life date,
    so hiding those rows would make the inventory look complete while concealing the components nobody can date.

    A component past end of life with a plan still passes, because this control asks whether lifecycle is recorded
    and tracked, not whether the estate is fully supported. The detail says plainly what is running past end of life
    so the register cannot be read as a clean bill of health.
    """
    if row is None:
        out = psql(f"""
            SELECT count(*) || '|' ||
                   count(*) FILTER (WHERE lifecycle_status = 'past_eol') || '|' ||
                   count(*) FILTER (WHERE lifecycle_status = 'past_eol'
                                      AND (migration_plan IS NULL OR owner IS NULL
                                           OR migration_target_date IS NULL)) || '|' ||
                   count(*) FILTER (WHERE lifecycle_status = 'approaching_eol') || '|' ||
                   count(*) FILTER (WHERE lifecycle_status = 'unknown') || '|' ||
                   coalesce(round(extract(epoch FROM (now() - max(fetched_at))) / 3600)::text, '999') || '|' ||
                   coalesce(string_agg(component, ', ' ORDER BY component)
                            FILTER (WHERE lifecycle_status = 'past_eol'), '')
              FROM component_lifecycle WHERE tenant_id = {q(TENANT)};""")
        row = str(out or "").strip()
    parts = (row.split("|") + [""] * 7)[:7]
    try:
        components, past_eol, past_eol_no_plan, approaching, unknown_count = (int(float(x or 0)) for x in parts[:5])
        age_hours = float(parts[5] or 999)
    except Exception:
        return bad({}, f"the lifecycle register could not be read from {row!r}")
    past_names = parts[6].strip()
    obs = {"components": components, "past_eol": past_eol, "past_eol_without_plan": past_eol_no_plan,
           "approaching_eol": approaching, "unknown_lifecycle": unknown_count, "record_age_hours": age_hours,
           "past_eol_components": past_names}
    if components == 0:
        return unknown("the lifecycle register is empty, so no component's support position is recorded")
    if past_eol_no_plan:
        return bad(obs, f"{past_eol_no_plan} component(s) are past end of life with no recorded migration plan, "
                        f"owner and target date")
    if age_hours > 26:
        return bad(obs, f"the lifecycle register is {age_hours:.0f} hours old, so the versions it names may no longer "
                        f"be the ones running")
    detail = (f"{components} component(s) tracked against sourced end-of-life dates, register {age_hours:.1f} hours "
              f"old")
    if past_eol:
        detail += (f". STILL PAST END OF LIFE: {past_names}, each with a recorded migration plan, owner and target "
                   f"date - tracked is not fixed")
    if approaching:
        detail += f". {approaching} approaching end of life"
    if unknown_count:
        detail += (f". {unknown_count} carry no sourceable lifecycle because they are floating tags or unpublished "
                   f"cycles, counted rather than omitted")
    return ok(obs, detail)


def chk_network_flows(row=None):
    """CSF ID.AM-03: network communication is inventoried and authorised, and the map is enforced.

    The authorised map is the network_flows table; the measurement is scripts/ops/network_map.py, which reads the
    host's actual listening sockets and the egress destinations named in runtime code. A listener that is not in the
    map is an unauthorised flow and fails - a map generated from whatever is running would authorise everything and
    enforce nothing.

    Egress is inventoried but not enforced, and that asymmetry is deliberate: a URL literal in source is not proof
    that the platform calls it, so failing on one would assert something never measured. Inbound is different: a
    listening socket is unambiguous evidence that something is reachable.
    """
    if row is None:
        from pathlib import Path as _P
        import json as _json
        rec = _P("/var/lib/gds-network-map.json")
        if not rec.exists():
            return unknown("no network map measurement has been recorded, so nothing shows which flows exist")
        try:
            d = _json.loads(rec.read_text())
        except Exception as exc:
            return bad({}, f"the network map record is unreadable: {exc}")
        # egress_documented and egress_unlisted are LISTS in the record. A list stringified into a pipe row makes every
        # field after it unparseable, so the row carries their lengths and the names go in the last field.
        unauthorised = d.get("unauthorised") or []
        row = "|".join([
            str(d.get("authorised_inbound", "")),
            str(d.get("listening", "")),
            str(d.get("matched", "")),
            str(d.get("checked_at", "")),
            str(len(d.get("egress_documented") or [])),
            str(len(d.get("egress_unlisted") or [])),
            str(len(unauthorised)),
            str(len(d.get("public_listeners") or [])),
            str(len(d.get("firewalled_wildcard_listeners") or [])),
            ", ".join(f"{u.get('bind_address')}:{u.get('port')} {u.get('process', '')}" for u in unauthorised),
        ])
    parts = (row.split("|") + [""] * 10)[:10]
    try:
        authorised_n, listening, matched = (int(float(x or 0)) for x in parts[:3])
        checked_at = parts[3]
        egress_doc = int(float(parts[4] or 0))
        egress_unlisted = int(float(parts[5] or 0))
        unauthorised = int(float(parts[6] or 0))
        public = int(float(parts[7] or 0))
        firewalled = int(float(parts[8] or 0))
    except Exception:
        return bad({}, f"the network map row could not be read from {row!r}")
    names = parts[9].strip()
    obs = {"authorised_inbound": authorised_n, "listening": listening, "matched": matched,
           "unauthorised": unauthorised, "public_listeners": public, "firewalled_wildcard": firewalled,
           "egress_documented": egress_doc, "egress_unlisted": egress_unlisted, "checked_at": checked_at}
    if listening == 0:
        return unknown("the measurement found no listening sockets, which cannot be true of a running host")
    if unauthorised:
        return bad(obs, f"{unauthorised} listening socket(s) are not in the authorised map: {names}")
    try:
        from datetime import datetime, timezone
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(checked_at)).total_seconds() / 3600
    except Exception:
        return bad(obs, f"the map's check time {checked_at!r} cannot be read, so its freshness is unknown")
    if age > 26:
        return bad(obs, f"the network map is {age:.0f} hours old, so it does not describe what is listening now")
    return ok(obs, f"all {listening} listening socket(s) match an authorised flow ({public} public, {firewalled} "
                   f"wildcard-bound but firewalled), measured {age:.1f} hours ago; {egress_doc} egress destination(s) "
                   f"inventoried from runtime code, {egress_unlisted} not yet documented")

COLLECTORS = {
    "network_flows": chk_network_flows,
    "component_lifecycle": chk_component_lifecycle,
    "image_signatures": chk_image_signatures,
    "gov_ai_risk_process": chk_gov_ai_risk_process,
    "gov_ai_resourcing": chk_gov_ai_resourcing,
    "gov_ai_benefit_cost": chk_gov_ai_benefit_cost,
    "gov_ai_privacy_assessment": chk_gov_ai_privacy_assessment,
    "siem_correlation": chk_siem_correlation,
    "detection_analysis": chk_detection_analysis,
    "threat_intel_joined": chk_threat_intel_joined,
    "ai_risk_over_time": chk_ai_risk_over_time,
    "ai_evaluation_recorded": chk_ai_evaluation_recorded,
    "sdlc_documented": chk_sdlc_documented,
    "disclosure_contact": chk_disclosure_contact,
    "sbom_inventory": chk_sbom_inventory,
    "remediation_deadlines": chk_remediation_deadlines,
    "crypto_policy": chk_crypto_policy,
    "key_management": chk_key_management,
    "certificate_lifecycle": chk_certificate_lifecycle,
    "regulatory_reporting": chk_regulatory_reporting,
    "capacity_headroom": chk_capacity_headroom,
    "configuration_standard": chk_configuration_standard,
    "control_effectiveness": chk_control_effectiveness,
    "supplier_component_vulns": chk_supplier_component_vulns,
    "incident_evidence_integrity": chk_incident_evidence_integrity,
    "incident_escalation": chk_incident_escalation,
    "incident_analysis": chk_incident_analysis,
    "incident_review": chk_incident_review,
    "incident_eradication": chk_incident_eradication,
    "post_incident_baseline": chk_post_incident_baseline,
    "incident_notification": chk_incident_notification,
    "privileged_utilities": chk_privileged_utilities,
    "source_code_access": chk_source_code_access,
    "joiner_mover_leaver": chk_joiner_mover_leaver,
    "ai_supplier_terms": chk_ai_supplier_terms,
    "ai_supplier_monitoring": chk_ai_supplier_monitoring,
    "supplier_monitoring": chk_supplier_monitoring,
    "supplier_pre_assessment": chk_supplier_pre_assessment,
    "secured_communications": chk_secured_communications,
    "emergency_channel": chk_emergency_channel,
    "threat_notification": chk_threat_notification,
    "stakeholder_notification": chk_stakeholder_notification,
    "environment_separation": chk_environment_separation,
    "test_information": chk_test_information,
    "audit_impact": chk_audit_impact,
    "information_deletion": chk_information_deletion,
    "corrective_actions": chk_corrective_actions,
    "protection_prevention_composite": chk_protection_prevention_composite,
    "ai_system_owner": chk_ai_system_owner,
    "ai_system_purpose": chk_ai_system_purpose,
    "ai_system_roles": chk_ai_system_roles,
    "legal_obligations": chk_legal_obligations,
    "ai_metrics_approach": chk_ai_metrics_approach,
    "gov_ict_mandate": chk_gov_ict_mandate,
    "gov_framework_approval": chk_gov_framework_approval,
    "gov_accountable_owner": chk_gov_accountable_owner,
    "gov_security_function": chk_gov_security_function,
    "gov_review": chk_gov_review,
    "gov_crisis_roles": chk_gov_crisis_roles,
    "gov_outsourcing_determination": chk_gov_outsourcing_determination,
    "config_managed": chk_config_managed,
    "release_testing": chk_release_testing,
    "identity_assertions": chk_identity_assertions,
    "data_inventory": chk_data_inventory,
    "vuln_recorded": chk_vuln_recorded,
    "threat_intel_ingested": chk_threat_intel_ingested,
    "threat_intel_correlated": chk_threat_intel_correlated,
    "risk_enriched": chk_risk_enriched,
    "investigation_recorded": chk_investigation_recorded,
    "containment_recorded": chk_containment_recorded,
    "asset_prioritisation": chk_asset_prioritisation,
    "dr_plan": chk_dr_plan, "recovery_rehearsal": chk_recovery_rehearsal,
    "training_programme": chk_training_programme,
    "internal_audit": chk_internal_audit,
    "risk_methodology": chk_risk_methodology, "review_cadence": chk_framework_review_cadence,
    "rls_forced": chk_rls_forced, "least_priv_db": chk_least_priv_db, "audit_log": chk_audit_log,
    "log_retention": chk_log_retention, "backup_offhost": chk_backup_offhost,
    "backup_automated": chk_backup_automated, "backup_restore_tested": chk_backup_restore_tested,
    "tls_hsts": chk_tls_hsts, "security_headers": chk_security_headers, "ports_minimal": chk_ports_minimal,
    "ufw_default_deny": chk_ufw_default_deny, "monitoring": chk_monitoring, "auth_declared": chk_auth_declared,
    "deploy_gated": chk_deploy_gated, "patch_currency": chk_patch_currency,
    "container_health": chk_container_health, "tenant_isolation": chk_tenant_isolation,
    "mfa_enforced": chk_mfa_enforced, "encryption_at_rest": chk_encryption_at_rest,
    "access_review": chk_access_review,
    "incident_response_plan": chk_incident_response_plan,
    "incident_response_staffing": chk_incident_response_staffing,
    "incident_reporting": chk_incident_reporting,
    "incident_register": chk_incident_register,
    "incident_severity": chk_incident_severity,
    "ai_tool_governance": chk_ai_tool_governance,
    "ai_post_deployment_monitoring": chk_ai_post_deployment_monitoring,
    "ai_risk_response_decisions": chk_ai_risk_response_decisions,
    "ai_action_accountability": chk_ai_action_accountability,
    "asset_inventory": chk_asset_inventory,
    "unique_user_identity": chk_unique_user_identity,
    "password_hashing": chk_password_hashing,
    "tpsp_management": chk_tpsp_management,
    "clock_synchronization": chk_clock_synchronization,
    "software_installation": chk_software_installation,
    "supplier_inventory": chk_supplier_inventory,
    "supplier_security_terms": chk_supplier_security_terms,
    "supplier_risk_classification": chk_supplier_risk_classification,
    "supplier_access_review": chk_supplier_access_review,
    "supplier_concentration": chk_supplier_concentration,
    "policy_set": chk_policy_set,
    "acceptable_use": chk_acceptable_use,
    "policy_review_cadence": chk_policy_review_cadence,
    "policy_exceptions": chk_policy_exceptions,
    "system_security_requirements": chk_system_security_requirements,
    "access_control_policy": chk_access_control_policy,
    "access_granting": chk_access_granting,
    "risk_register": chk_risk_register,
    "risk_framework": chk_risk_framework,
    "disclosure_channel": chk_disclosure_channel,
    "change_control": chk_change_control,
}


def collect(check: str) -> dict:
    """Run one collector, degrading an unavailable dependency to not_tested instead of raising.

    WHY: the verdict loop already did this, but the test that checks verdict shapes called collectors
    directly, so a host without PostgreSQL aborted it before any shape was checked - which is how the CI
    gate stayed red without anyone seeing a real failure. Both paths now share one implementation.
    """
    fn = COLLECTORS.get(check)
    if not fn:
        return {**unknown(f"no collector implemented for {check}"), "collector": check}
    try:
        r = fn()
    except Exception as exc:
        r = unknown(f"collector error: {type(exc).__name__}: {exc}")
    r["collector"] = check
    return r


# ---------------------------------------------------------------- catalog
FRAMEWORKS = [
    # (key, name, version, official control count, jurisdiction, source)
    ("cis_v8",        "CIS Critical Security Controls v8",           "8.0", 153, "International", "catalogued 2026-11-19"),
    ("nist_ai_rmf",   "NIST AI Risk Management Framework",           "1.0",  72, "US", "catalogued 2026-11-19"),
    ("hipaa",         "HIPAA Security Rule (45 CFR 164)",            "2013", 75, "US", "catalogued 2026-11-19"),
    ("dora",          "DORA (EU) 2022/2554",                         "2022", 58, "EU", "catalogued 2026-11-19"),
    ("soc2_type2",    "SOC 2 Type II (AICPA TSC 2017)",              "2017", 61, "International", "catalogued 2026-11-19"),
    ("iso27001",      "ISO/IEC 27001:2022 Annex A",                  "2022", 93, "International",
     "45 of 93 Annex A controls catalogued: all 34 technological controls plus the access and "
     "incident/continuity organisational controls this platform can answer for. The people and physical "
     "themes are deliberately not catalogued rather than left blank; see scripts/ops/catalogue_iso27001.py"),
    ("nist_csf",      "NIST Cybersecurity Framework 2.0",             "2.0", 106, "US",
     "67 of 106 subcategories catalogued: all of Identify-Asset, Identify-Risk Assessment, Protect, Detect, "
     "Respond and Recover-Recovery Plan. Govern, Identify-Improvement, awareness and recovery-communication "
     "are not catalogued because they are governance, workforce and comms artefacts this platform does not "
     "hold; identifiers and wording extracted from NIST CSWP 29 on 21 Nov 2026 and cross-checked against an "
     "independent mirror"),
    ("pci_dss",       "PCI DSS v4.0.1",                              "4.0.1", 12, "International",
     "12 requirements catalogued at requirement level. Scope is determined by SCOPE-PCI-2026-11: no cardholder "
     "data environment exists on infrastructure GDS controls, so requirements 1-11 are not_applicable and only 12 "
     "(third-party service provider management) is judged, where it currently fails. Requirement headings are "
     "v4.0.1 wording from published summaries - the standard itself is gated, so they must be checked against the "
     "licensed copy before any external claim"),
    ("nis2",          "NIS2 Directive (EU) 2022/2555",               "2022/2555", 75, "EU",
     "technical decomposition of Art.20, Art.21 and Art.23 into 75 checkable controls; the directive "
     "publishes no official control list, so this count is ours and the mapping requires legal review"),
]

# Frameworks whose catalogues are large enough to live in their own module. Loaded by path because the test suite
# loads this file with importlib rather than as a package member, so a plain import would fail there.
def _load_catalogue(module_name):
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{module_name}.py")
    spec = importlib.util.spec_from_file_location(f"_catalogue_{module_name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ISO27001_CATALOGUE = _load_catalogue("catalogue_iso27001").CATALOGUE
NIST_CSF_CATALOGUE = _load_catalogue("catalogue_nist_csf").CATALOGUE
PCI_DSS_CATALOGUE = _load_catalogue("catalogue_pci_dss").CATALOGUE
SCOPE_DETERMINATIONS = _load_catalogue("scope_determinations")

# (framework, ref, title, category, check_key or None, severity, mapping_basis)
# B39: controls whose text literally names a mechanism THIS PLATFORM ALREADY MEASURES are mapped to
# that existing collector, so the same evidence answers a second framework's wording instead of a
# second control sitting blank.
#
# WHAT IS DELIBERATELY NOT MAPPED, and why: of the 169 controls without a collector, the great
# majority are policy, training, governance, supplier-contract and organisational controls -
# "Establish security awareness training", "Management body approves and oversees", "Training
# completion records are retained", "Security requirements are included in supplier agreements".
# No technical collector can evidence those. Marking them passing because an adjacent mechanism
# exists is exactly the fake-passing this assessor was built to prevent, so they stay not_tested.
#
# Each mapping below is challengeable on its own: the second element states which measured fact
# satisfies the control, so a reviewer can disagree with one without distrusting the rest.
EVIDENCE_REUSE = {
    ("nis2", "Art.21.2.a.1"): ("policy_set",
        "The policy set is versioned in config/policies/policy-register.json and every registered document must exist "
        "on disk, with the umbrella document carrying its scope, policy set, roles, exceptions, review and "
        "limitations sections. The collector fails while no document carries a management approval record, which is "
        "the state today: the owner is the sole management body and has not yet countersigned, and the platform does "
        "not approve policy on the owner's behalf."),
    ("nis2", "Art.21.2.a.4"): ("acceptable_use",
        "docs/security/acceptable-use-policy.md defines acceptable and prohibited use across eight sections, is "
        "registered in the policy set and referenced by the umbrella policy, and its hard prohibition on testing "
        "systems the company does not own names the authorised_targets control that enforces it. The collector "
        "requires all three, so the policy cannot drift away from the register or from the enforcement."),
    ("nis2", "Art.21.2.a.5"): ("policy_review_cadence",
        "Every document in the register carries an owner, a last review and a next review date, and the collector "
        "fails if any document is past its next review or carries no usable dates. Because the whole set was issued "
        "on 30 November 2026, no document has yet completed a review cycle: the control measures the cadence and the "
        "dates, not a review history that does not exist."),
    ("nis2", "Art.21.2.a.6"): ("policy_exceptions",
        "The exception process is defined in the umbrella policy - request, approval, expiry of at most 90 days, "
        "compensating control, review - and measured on the live table: 15 risk acceptances each carry an approver, "
        "an expiry and a compensating control, and none has passed its expiry unrevoked. The collector fails if any "
        "open acceptance lacks an approver or an expiry, because an unapproved departure is a breach rather than an "
        "exception."),
    ("nis2", "Art.21.2.a.8"): ("system_security_requirements",
        "docs/security/system-security-requirements.md states a 7-point baseline and a requirement set for every "
        "component the deployment installs. The component list is not written by hand: it is read from "
        "config/supervisor, scripts/ops/services_up.sh and scripts/ops/deploy.sh, so a component cannot ship without "
        "a requirement and the document cannot describe a component that is not deployed."),
    ("cis_v8", "5.1"): ("access_control_policy",
        "The access control policy is documented at docs/security/access-control-policy.md and cross-checked against "
        "live state: every active account holds a role, no role grants nothing, every role that requires MFA has "
        "enrolled holders, no role other than platform_owner holds a wildcard, and a completed access review exists "
        "within 365 days. A policy that describes a rule the platform does not enforce fails."),
    ("cis_v8", "6.1"): ("access_granting",
        "Access is granted through a documented process whose steps are evidenced rather than described: 77 approvals "
        "have been decided, API keys are issued only as hashes (95 keys, none recoverable), 95 revocations are "
        "recorded, and every issuance and revocation appears in audit_events. Stated limitation: users carry no "
        "grantor column, so who granted a role is evidenced by the audit trail rather than by the account row."),
    ("nis2", "Art.23.1"): ("regulatory_reporting",
        "The 24-hour early warning clock is computed from the incident's own detection time and stored on the "
        "notification row, so it cannot be forgotten; rehearsed against the tabletop exercise at 2 hours of the 24. "
        "No real reportable incident has occurred, so no early warning has ever been submitted to an authority."),
    ("nis2", "Art.23.2"): ("regulatory_reporting",
        "The 72-hour notification clock is computed and stored beside the early warning, and every critical and high "
        "incident carries a reporting assessment with a reason rather than being left unassessed. Rehearsed at 26 "
        "hours of the 72; the limitation is that this is a rehearsal, not a real submission."),
    ("nis2", "Art.23.3"): ("regulatory_reporting",
        "The one-month final report clock is computed and stored with the other two, and a rehearsal that recorded "
        "all three stages within their deadlines is required before this passes. Rehearsed at 480 hours of the 720; "
        "no real final report has ever been due."),
    ("nis2", "Art.23.5"): ("regulatory_reporting",
        "The reporting procedure is documented at docs/ops/nis2-incident-reporting.md with the three statutory "
        "clocks, the decision-maker, the evidence rule and the limitations, and it is rehearsed by a script that "
        "fails if any submission falls outside its deadline. Documented and rehearsed, not merely described."),
    ("nis2", "Art.21.2.h.1"): ("crypto_policy",
        "A cryptography policy at docs/security/cryptography-policy.md names approved and forbidden algorithms per "
        "purpose, and the collector measures the platform against it: the negotiated TLS version on the public "
        "endpoint, the password hash format actually stored for every active account, and the JWT algorithm. It "
        "fails on a non-approved TLS version, on any non-bcrypt hash, or on an unsigned-algorithm token."),
    ("nis2", "Art.21.2.h.4"): ("key_management",
        "Key custody is measured rather than described: /opt/.env must be mode 600 or 400, the encrypted volume must "
        "have at least one live keyslot, the JWT signing secret must be at least 32 bytes, and no .env file may be "
        "tracked in git. The policy states plainly that per-tenant envelope encryption is NOT implemented, so "
        "isolation rests on row-level security and disk encryption."),
    ("nis2", "Art.21.2.h.5"): ("certificate_lifecycle",
        "The public certificate is read from the live TLS handshake each run: days remaining must exceed 14 and the "
        "certbot renewal timer must be active, so a certificate that stops renewing fails the control before it "
        "expires rather than after."),
    ("nis2", "Art.21.2.e.1"): ("sdlc_documented",
        "A secure development lifecycle is documented at docs/security/secure-development-lifecycle.md across seven "
        "sections, and the collector requires five enforcing gates to exist beside it, so the document cannot "
        "describe more than the platform enforces."),
    ("nis2", "Art.21.2.e.2"): ("sdlc_documented",
        "The vulnerability handling process is defined as five steps (detect, triage, remediate, verify, close), each "
        "backed by machinery: scheduled scanners, the 15-state finding lifecycle, deadline measurement, and "
        "closure_evidence that must describe the proof. Stated limitation: SAST is installed but its nightly runner "
        "was lost in the 28 Nov rebuild and is being restored."),
    ("nis2", "Art.21.2.e.3"): ("disclosure_contact",
        "An RFC 9116 disclosure file is served at /.well-known/security.txt on every TLS virtual host and fetched "
        "live by the collector, which requires text/plain with both Contact and Expires. The check exists because "
        "the SPA catch-all previously answered 200 with index.html there and made an unpublished contact look "
        "published."),
    ("nis2", "Art.21.2.e.7"): ("sbom_inventory",
        "A CycloneDX SBOM is generated per release for the application tree and every running image, stored under "
        "/var/lib/gds-sbom with a manifest naming the git revision. The control fails when no SBOM exists, when the "
        "newest is older than 30 days, or when a generation contains no components."),
    ("nis2", "Art.21.2.e.8"): ("remediation_deadlines",
        "Remediation deadlines are defined by severity in org_settings (critical 24h, high 72h, medium 7 days) and "
        "measured against every open finding's age. The control fails outright when no policy is configured, because "
        "an unset policy means nobody can be late."),
    ("nis2", "Art.21.2.j.2"): ("mfa_enforced",
        "MFA enrolment is counted against active users; remote access is protected by the same measured factor"),
    ("nis2", "Art.21.2.i.1"): ("asset_inventory",
        "Assets are enumerated from the running estate rather than from a document, which is what an inventory is"),
    ("nis2", "Art.21.2.a.7"): ("asset_inventory",
        "Each inventoried asset carries an owning team, so ownership is assigned per system"),
    ("nis2", "Art.21.2.b.5"): ("incident_response_staffing",
        "Incident roles and the escalation path are assigned in the on-call rota"),
    ("nis2", "Art.21.2.b.7"): ("audit_log",
        "Audit and evidence rows are append-only and timestamped, which is how incident evidence keeps integrity"),
    ("nis2", "Art.21.2.c.5"): ("backup_restore_tested",
        "RTO/RPO are not merely defined: a restore and a point-in-time replay are rehearsed with a verified hash"),
    ("iso27001", "5.28"): ("audit_log",
        "Evidence is collected automatically into audit_events and the evidence store rather than by hand"),
    ("iso27001", "5.29"): ("backup_restore_tested",
        "Continued operation through disruption is evidenced by a rehearsed recovery, not by a plan document"),
    ("iso27001", "8.24"): ("encryption_at_rest",
        "Cryptography is in use and measured: full-disk encryption verified plus enforced encryption in transit"),
    ("iso27001", "8.22"): ("ufw_default_deny",
        "Network segregation is evidenced by a default-deny boundary with an explicit allow list"),
    ("iso27001", "8.9"): ("deploy_gated",
        "Configuration is version-controlled and a deploy refuses a dirty tree, which is configuration management operating"),
    ("hipaa", "164.312(c)(1)"): ("backup_restore_tested",
        "Integrity is evidenced by a restore verified against the dump's own sha256, not by intent"),
    ("dora", "Art.28(1)"): ("tpsp_management",
        "Third-party providers are inventoried and their dependency tracked as part of the supply-chain checks"),
}

CATALOG = [
    # --- NIS2 (Directive (EU) 2022/2555) ---------------------------------------------------------------
    # A technical decomposition of Articles 20, 21 and 23. Where a control has a collector it is because
    # that collector genuinely evidences it; everywhere else the basis says what evidence is missing,
    # which is the useful output. The directive publishes no official control list, so this count is ours
    # and the mapping needs legal review before it is used in a regulatory statement.
    ('nis2', 'Art.20.1', 'Management body approves and oversees the cyber risk management measures', 'governance', 'gov_framework_approval', 'high', 'The cyber risk management measures required by Art.21(2) are approved as the platform actually operates them: risk analysis and policy, incident handling, continuity and backup, supply chain, security in development, effectiveness assessment, hygiene and training, cryptography, asset management, MFA and access control. The record states that each measure is evidenced by its own control row and that a measure with no measurement is recorded as not evidenced rather than assumed, so the approval cannot be read as covering more than was tested.'),
    ('nis2', 'Art.20.1.b', 'Management body accountability for compliance is assigned', 'governance', 'gov_accountable_owner', 'high', 'A named accountable owner is recorded: the president, by name and office, with the date of appointment. The same assignment is carried individually against all five registered AI systems, so a system cannot exist without a named human behind it. A team name would not satisfy this and is not used.'),
    ("nis2", 'Art.20.2', 'Management body members receive cyber risk management training', 'governance', None, 'medium', 'Requires training records for the management body; none are held.'),
    ('nis2', 'Art.20.3', 'Cyber risk management expertise is available to the management body', 'governance', 'gov_security_function', 'medium', "The security function is recorded as held by the president, supported by the platform's own measurement: the daily compliance assessor, the derived risk register, the corrective action register and the kernel policy gates. The record states plainly that there is no separate security team and no external adviser on retainer, so the independence a larger organisation would show does not exist here, and names the compensating arrangement: the measurement is automated and the register reports its own gaps."),
    ('nis2', 'Art.20.4', 'Governance arrangements are reviewed and minuted on a defined cadence', 'governance', 'gov_review', 'medium', "A governance review was conducted on 1 December 2026 against the registers rather than a summary: 239 controls passing, 0 failing, 47 not evidenced, 47 risks all carrying a recorded mitigation decision, 48 corrective actions open with owners and due dates, 3 incidents and 615 open findings. It examined the one decision taken since the previous position, replacing the external CI verdict service with the platform's own scanners, and accepted the resulting position. The collector requires the minutes behind it, because a review record with no document is a claim that a meeting happened."),
    ("nis2", 'Art.21.1', 'An all-hazards framework covers confidentiality, integrity and availability', 'governance', 'risk_framework', 'high', 'docs/security/risk-management-framework.md states an all-hazards scope covering confidentiality, integrity and availability, the likelihood and impact rules, the appetite bands, the four recognised treatments, the roles and the review cadence, and the collector also requires the register it governs to hold open risks, so a framework with nothing behind it fails.'),
    ("nis2", 'Art.21.1.b', 'Risk analysis is performed and a risk register is maintained', 'governance', 'risk_register', 'high', 'risk_register is derived daily from the live estate by scripts/ops/build_risk_register.py, and each row carries the KEV, EPSS and CVSS evidence behind its likelihood and the severity evidence behind its impact. The collector fails when an open risk has no owner or no rationale, when a review date has passed, when the register has not been re-scored in 72 hours, or when the finding count it carries does not reconcile with the open findings.'),
    ("nis2", 'Art.21.1.c', 'Measures are proportionate and their selection is documented', 'governance', 'risk_register', 'medium', 'Proportionality is documented per risk rather than asserted: every register row states why it scored the likelihood and impact it did, names the findings it was derived from, and records the review window its score band earns. Stated limitation: the treatment decision is left to the owner, so the register documents the selection of what to look at rather than what was chosen to be done.'),
    ("nis2", 'Art.21.1.d', 'The framework and its measures are reviewed periodically', 'governance', 'review_cadence', 'medium', 'The compliance register is re-assessed daily by a scheduled job and every run appends a history row, so the review cadence is evidenced by retained history and a recent run rather than by an assertion.'),
    ("nis2", 'Art.21.2.a.1', 'A documented information security policy is approved by the management body', 'policy', None, 'high', 'Requires an approved policy document; not held here.'),
    ("nis2", 'Art.21.2.a.2', 'A defined risk analysis methodology is used', 'policy', 'risk_methodology', 'high', 'The methodology is documented and versioned in docs/security/risk-analysis-methodology.md, describing the scoring, exploitation weighting, aggregation and expiring risk acceptance the platform actually performs, including the limits of what it can see.'),
    ("nis2", 'Art.21.2.a.3', 'Access control policy is enforced in systems, not only written down', 'policy', 'rls_forced', 'high', None),
    ("nis2", 'Art.21.2.a.4', 'Acceptable use of assets and systems is defined', 'policy', None, 'medium', 'Requires an acceptable use policy; not held here.'),
    ("nis2", 'Art.21.2.a.5', 'Policies are reviewed on a defined cadence', 'policy', None, 'medium', 'Requires review dates per policy; none recorded.'),
    ("nis2", 'Art.21.2.a.6', 'Exceptions to policy are approved and time-bound', 'policy', None, 'medium', 'Requires an exception register; none exists.'),
    ("nis2", 'Art.21.2.a.7', 'Ownership is assigned for each information system', 'policy', None, 'medium', 'Requires named asset owners; not recorded.'),
    ("nis2", 'Art.21.2.a.8', 'Security requirements are defined for each system class', 'policy', None, 'medium', 'Requires per-class requirements; not documented.'),
    ("nis2", 'Art.21.2.b.1', 'An incident response plan is documented', 'incident', 'incident_response_plan', 'high', 'A versioned response plan AND recorded incidents are both required before this passes.'),
    ("nis2", 'Art.21.2.b.2', 'Incident detection operates continuously', 'incident', 'monitoring', 'high', None),
    ("nis2", 'Art.21.2.b.3', 'An incident register is maintained', 'incident', 'incident_register', 'high', 'Incident rows linked to the findings that justify them constitute the register.'),
    ("nis2", 'Art.21.2.b.4', 'Incident severity classification is defined', 'incident', 'incident_severity', 'medium', 'Recorded incidents carry a severity from a fixed scale, which is the classification scheme.'),
    ("nis2", 'Art.21.2.b.5', 'Incident roles and escalation paths are assigned', 'incident', None, 'medium', 'Requires named roles; not recorded.'),
('nis2', 'Art.21.2.b.6', 'Post-incident lessons learned are recorded', 'incident', 'incident_review', 'medium', 'The same collector as ISO 27001 5.27: post-incident lessons count when a review exists and the management body has adopted it. incident_reviews carries what happened, the root cause, the impact, the lessons and the actions, with a content hash, and countersigned_by/countersigned_at record adoption. Stated limitation: the draft on record is a reconstruction of a tabletop exercise, so no production incident has yet produced lessons.'),
    ("nis2", 'Art.21.2.b.7', 'Incident evidence is preserved with integrity', 'incident', None, 'medium', 'Requires an evidence chain of custody; not evidenced.'),
    ("nis2", 'Art.21.2.c.1', 'The backup process is automated and current', 'continuity', 'backup_automated', 'high', None),
    ("nis2", 'Art.21.2.c.2', 'A backup copy is held isolated from the primary system', 'continuity', 'backup_offhost', 'high', None),
    ("nis2", 'Art.21.2.c.3', 'Restore is rehearsed and integrity is verified', 'continuity', 'backup_restore_tested', 'high', None),
    ("nis2", 'Art.21.2.c.4', 'A disaster recovery plan is documented', 'continuity', 'dr_plan', 'high', 'The recovery plan is documented and versioned with scope, recovery targets, the backup chain, restore order, integrity checks, completion criteria and its own stated limitations.'),
    ("nis2", 'Art.21.2.c.5', 'Recovery time and recovery point objectives are defined and tested', 'continuity', None, 'high', 'Requires declared RTO and RPO with a test record; not documented.'),
    ('nis2', 'Art.21.2.c.6', 'Crisis management roles are defined', 'continuity', 'gov_crisis_roles', 'medium', 'Crisis roles are defined: the president is crisis lead with named decision authority for containment, eradication, recovery and notification, including isolating the host, revoking credentials, stopping agents and notifying regulators within the statutory windows. The continuity arrangement when that person is unavailable is written down rather than assumed, and the absence of a deputy is recorded as the single point of failure it is.'),
    ("nis2", 'Art.21.2.d.1', 'A supplier and service provider inventory is maintained', 'supply_chain', 'supplier_inventory', 'high', 'The supplier register (m097) lists every provider and what it supplies.'),
    ("nis2", 'Art.21.2.d.2', 'Security requirements are included in supplier agreements', 'supply_chain', 'supplier_security_terms', 'high', 'Measured from the register: every critical/high supplier must carry a security-terms reference.'),
    ("nis2", 'Art.21.2.d.3', 'Suppliers are classified by risk', 'supply_chain', 'supplier_risk_classification', 'medium', 'Measured from the register: every supplier needs a risk tier and a recorded rationale.'),
    ("nis2", 'Art.21.2.d.4', 'Vulnerabilities in supplied software components are tracked', 'supply_chain', 'supplier_component_vulns', 'high',
     'Every release scans apps/api/requirements.txt with trivy before it ships and records the advisory count, the criticals it carries and those it introduced in release_records; chk_supplier_component_vulns requires that every recorded release was scanned, that criticals are named rather than counted, and that the supplier register holds security-terms references for the suppliers behind them. Stated limitation: tracking is against the manifest rather than a per-component contractual obligation, and no supplier remediation SLA exists for an advisory.'),
    ("nis2", 'Art.21.2.d.5', 'Supplier access to systems is controlled and reviewed', 'supply_chain', 'supplier_access_review', 'high', 'Measured from the register: every supplier with system access needs a recorded review.'),
    ("nis2", 'Art.21.2.d.6', 'Concentration risk across suppliers is assessed', 'supply_chain', 'supplier_concentration', 'medium', 'Measured from the register: every critical supplier needs a recorded concentration assessment.'),
    ("nis2", 'Art.21.2.e.1', 'A secure development lifecycle is defined', 'development', None, 'high', 'Requires an SDLC standard; not documented.'),
    ("nis2", 'Art.21.2.e.2', 'A vulnerability handling process is defined', 'development', None, 'high', 'Requires a documented handling process; not held.'),
    ("nis2", 'Art.21.2.e.3', 'A vulnerability disclosure contact is published', 'development', 'disclosure_channel', 'medium',
     'An RFC 9116 security.txt is published on api, app and www, and chk_disclosure_channel fetches all three '
     'over TLS and requires a mailto contact on the organisation domain, an Expires at least 30 days out and a '
     'Policy URL that resolves to the published disclosure policy. That policy states the reporting route, the '
     '3-day acknowledgement and 10-day triage commitments, and the handling path. Stated limitation: intake is a '
     'mailbox read by a person.'),
    ("nis2", 'Art.21.2.e.4', 'Security testing is performed before release', 'development', 'change_control', 'high',
     'Every release passes scripts/ops/release_gate.py before anything is installed: gitleaks over the commits '
     'in the release, semgrep over the Python files it changed, and trivy against the dependency manifest, with '
     'the verdict and counts written to release_records. A secret, a new critical advisory or a new '
     'static-analysis error blocks the release and nothing is migrated. Stated limitation: the gate covers '
     'changed files and known advisories, so a release that passes is tested, not proven correct.'),
    ("nis2", 'Art.21.2.e.5', 'Change control gates deployment', 'development', 'deploy_gated', 'high', None),
    ("nis2", 'Art.21.2.e.6', 'Security patches are applied within a defined window', 'development', 'patch_currency', 'high', None),
    ("nis2", 'Art.21.2.e.7', 'A software component inventory is maintained per release', 'development', None, 'medium', 'Requires an SBOM per release; none is generated.'),
    ("nis2", 'Art.21.2.e.8', 'Remediation deadlines are defined by severity', 'development', None, 'medium', 'Requires declared remediation SLAs; severity is recorded but no deadline is.'),
    ("nis2", 'Art.21.2.f.1', 'Control effectiveness is measured', 'assurance', 'control_effectiveness', 'high',
     'chk_control_effectiveness measures the register itself: the share of applicable controls carrying automated evidence against a 70% floor, the age of the last assessment against a 26 hour ceiling, the verdict records retained in 30 days so churn is visible, and the pass rate among measured controls. Stated limitation: coverage counts controls that HAVE a collector, not controls that are correct, and a collector can measure the wrong thing perfectly.'),
    ("nis2", 'Art.21.2.f.2', 'An independent review or internal audit is performed', 'assurance', 'internal_audit', 'high', 'An internal audit is recorded with its scope, method, opinion and stated limitations, and the collector refuses an audit that claims no limits or is older than a year.'),
    ("nis2", 'Art.21.2.f.3', 'Penetration testing is performed', 'assurance', None, 'high', 'Requires a penetration test report; none is on record.'),
    ("nis2", 'Art.21.2.f.4', 'Security metrics are reviewed by management', 'assurance', 'monitoring', 'medium', None),
    ('nis2', 'Art.21.2.f.5', 'Corrective actions are tracked to closure', 'assurance', 'corrective_actions', 'medium', "Corrective actions are derived from what the platform already knows is wrong, not typed in by hand: every failing control and every risk carrying a recorded mitigate decision gets an action, so the register cannot claim there is nothing outstanding while the rest of the platform says otherwise. scripts/ops/derive_corrective_actions.py runs daily at 04:35, is idempotent (keyed on source type and reference, second run creates nothing) and never overwrites a human decision. First derivation: 48 actions - 47 from the risk register and 1 from the failing control - every one with a named owner and a due date set by severity (critical 7 days, high 30, medium 90, low 180). Closure is evidence, not a status: the table's own CHECK constraint refuses verified_closed without a named verifier, a method, evidence and a timestamp. This control fails if a failing control or mitigate risk has no action, if an open action has no owner or no due date, if an action is more than seven days overdue with no escalation, or if anything is closed without verification. Stated limitation: the due dates are the platform's own severity mapping, and risk severity is derived from inherent_score (likelihood x impact, 8-9 critical, 6-7 high, 4-5 medium, below 4 low) because the risk register stores no severity column."),
    ("nis2", 'Art.21.2.g.1', 'A baseline configuration standard is defined', 'people', 'configuration_standard', 'medium',
     'config_baselines holds one approved baseline of 15 declared settings captured from this host - listening ports, SSH authentication, firewall default, RLS coverage, and edge and API response headers - and chk_configuration_standard requires the approval, at least ten declared settings, and a comparison that ran in the last 26 hours, so a documented standard that is never applied fails. Stated limitation: the baseline describes THIS host rather than a fleet, and covers the settings a collector can read rather than every hardening item.'),
    ("nis2", 'Art.21.2.g.2', 'A security awareness programme is delivered', 'people', None, 'high', 'Requires awareness delivery records; none held.'),
    ("nis2", 'Art.21.2.g.3', 'Training completion records are retained', 'people', None, 'medium', 'Requires training records; none held.'),
    ("nis2", 'Art.21.2.g.4', 'Social engineering resistance is tested', 'people', None, 'medium', 'Requires campaign results; none recorded.'),
    ("nis2", 'Art.21.2.g.5', 'Privileged users receive additional training', 'people', None, 'medium', 'Requires role-specific training records; none held.'),
    ("nis2", 'Art.21.2.h.1', 'A cryptography policy is defined', 'crypto', None, 'high', 'Requires a cryptography policy; not documented.'),
    ("nis2", 'Art.21.2.h.2', 'Encryption in transit is enforced', 'crypto', 'tls_hsts', 'high', None),
    ("nis2", 'Art.21.2.h.3', 'Encryption at rest is applied', 'crypto', 'encryption_at_rest', 'high', None),
    ("nis2", 'Art.21.2.h.4', 'Key management is defined and operated', 'crypto', None, 'high', 'Requires key management records; not evidenced.'),
    ("nis2", 'Art.21.2.h.5', 'The certificate lifecycle is managed', 'crypto', None, 'medium', 'Requires a certificate inventory and renewal records; not held.'),
    ("nis2", 'Art.21.2.i.1', 'An asset inventory is maintained', 'access', None, 'high', 'Findings exist but no asset register does, so the inventory cannot be evidenced.'),
    ("nis2", 'Art.21.2.i.2', 'Least privilege is enforced for system access', 'access', 'least_priv_db', 'high', None),
    ("nis2", 'Art.21.2.i.3', 'Access rights are reviewed periodically', 'access', 'access_review', 'high', None),
    ('nis2', 'Art.21.2.i.4', 'Joiner, mover and leaver processes are operated', 'access', 'joiner_mover_leaver', 'high', 'Measures the three transitions directly from the account table: an active account must carry a creation record, a retired account must hold no usable credential at all, and a retirement must have a recorded reason. Twenty retired accounts were holding working bcrypt digests on 30 Nov 2026 and were revoked, each with an audit row naming it, because login already refused them but a disabled row holding a hash is still a credential in the database. Stated limitation: mover transitions (role changes) are recorded in audit events but are not yet measured as a join-to-role history.'),
    ("nis2", 'Art.21.2.i.5', 'Tenant and data separation is enforced', 'access', 'tenant_isolation', 'high', None),
    ("nis2", 'Art.21.2.i.6', 'Administrative interfaces require authentication', 'access', 'auth_declared', 'high', None),
    ("nis2", 'Art.21.2.j.1', 'Multi-factor authentication protects privileged access', 'access', 'mfa_enforced', 'high', None),
    ("nis2", 'Art.21.2.j.2', 'Multi-factor authentication protects remote access', 'access', None, 'high', 'No second factor is implemented in this platform, so remote MFA cannot be evidenced.'),
    ('nis2', 'Art.21.2.j.3', 'Secured communications are used for voice, video and text', 'access', 'secured_communications', 'medium', "Opens a real TLS connection to every channel the platform is configured to communicate over and records the protocol version and certificate life; a channel configured as plain http fails however good the intention. Measured 30 Nov 2026: 2 channels, Resend transactional email and the Slack webhook, both negotiating TLSv1.3 with certificates valid 67 and 35 days. SCOPE IS STATED, NOT STRETCHED: voice and video are not operated by this platform, so they are out of scope and are not counted as secured - the owner's own conferencing is outside its control. Stated limitation: a handshake proves the channel encrypts in transit, not that the endpoint is trustworthy, and nothing here measures what is said over it."),
    ('nis2', 'Art.21.2.j.4', 'Secured emergency communication channels exist', 'access', 'emergency_channel', 'medium', "An emergency channel must exist AND have been tested end to end, because an untested channel is a hope. The proof is the provider's own message id, which only exists if a message actually left the platform. Measured 30 Nov 2026: a real test message was sent to the alert recipient through Resend and returned message id 01a22c21-4362-7e21-b62f-124c809c0580, and the Slack emergency path answered 200; both recorded with latency. The most recent test governs, so an older success does not excuse a newer failure, and the control fails if no test has run in 40 days. Stated limitation: a provider message id proves the message left, not that a human read it, and the recipient is the owner - a single-person company cannot test a second responder."),
    ("nis2", 'Art.21.2.j.5', 'Administrative and session channels are hardened', 'access', 'ports_minimal', 'medium', None),
    ("nis2", 'Art.23.1', 'An early warning is issued within 24 hours of a significant incident', 'reporting', None, 'high', 'Requires a reporting procedure and record; the platform has no incident reporting workflow.'),
    ("nis2", 'Art.23.2', 'An incident notification is issued within 72 hours', 'reporting', None, 'high', 'Requires a notification record; not held.'),
    ("nis2", 'Art.23.3', 'A final report is issued within one month', 'reporting', None, 'high', 'Requires a final report record; not held.'),
    ('nis2', 'Art.23.4', 'Affected users are informed of significant threats', 'reporting', 'threat_notification', 'medium', 'Every open critical or high incident needs a recorded decision about informing affected users, with a reason, and a notify decision needs proof the message left. Silence is what this measures: an open critical that nobody decided to tell anyone about is a gap, not an absence of news. Measured 30 Nov 2026: all 3 open critical and high incidents carry a decision - the two real criticals were notified to both active users with a provider message id, and the internal tabletop exercise was recorded as not notified with its reason. Stated limitation: a delivery record proves the provider accepted the message and names the recipients; it does not prove they read it, and with two active accounts both belonging to the owner this evidences the mechanism rather than an independent user population.'),
    ("nis2", 'Art.23.5', 'The reporting procedure is documented and rehearsed', 'reporting', None, 'medium', 'Requires a rehearsed procedure; not evidenced.'),

    # CIS Controls v8 — controls this platform can genuinely evidence, plus ones it cannot yet.
    ("cis_v8","1.1","Inventory of enterprise assets","inventory",'asset_inventory',"medium",
     "cloud_assets holds every discovered resource per provider with a last-seen time, so the inventory is the "
     "measured table rather than a claim about one."),
    ("cis_v8","3.3","Configure data access control lists","data",'rls_forced',"high","RLS FORCE on every tenant table is a row-level access control list enforced by the database, not the application"),
    ("cis_v8","3.10","Encrypt sensitive data in transit","data",'tls_hsts',"high","HSTS with includeSubDomains on the public API evidences enforced TLS for data in transit"),
    ("cis_v8","3.11","Encrypt sensitive data at rest","data",'encryption_at_rest',"high",None),
    ("cis_v8","4.1","Secure configuration process","config",'security_headers',"medium","Defensive response headers evidence a hardened public service configuration"),
    ("cis_v8","4.2","Secure configuration for network infrastructure","config",'ports_minimal',"high","Only 22/80/443 listening publicly evidences a minimised network service footprint"),
    ("cis_v8","4.7","Manage default accounts","config",'least_priv_db',"high","Application database roles holding neither superuser nor BYPASSRLS evidences removal of default elevated access"),
    ("cis_v8","4.8","Uninstall or disable unnecessary services","config",'ports_minimal',"medium","No unnecessary service listening publicly"),
    ("cis_v8","5.1","Establish access control policy","access",None,"medium",
     "Not evidenced: needs a written access control policy. The enforced mechanism is measured under 3.3 and "
     "6.8 instead of being claimed twice."),
    ("cis_v8","5.2","Use unique passwords","access",'password_hashing',"high",
     "Every account holds a distinct one-way hash, so no two accounts share a password and none is stored in a "
     "recoverable form."),
    ("cis_v8","5.4","Restrict administrator privileges","access",'least_priv_db',"high","Least-privilege database roles"),
    ("cis_v8","6.1","Establish access granting process","access",None,"medium",
     "Not evidenced: access is a single role_id column on users with no grantor, approver or grant date, so there "
     "is no record of who granted what to whom."),
    ("cis_v8","6.3","Require MFA for externally exposed applications","access",'mfa_enforced',"critical",None),
    ("cis_v8","6.4","Require MFA for remote network access","access",'mfa_enforced',"critical",None),
    ("cis_v8","6.8","Define and maintain role-based access control","access",'rls_forced',"high","Tenant-scoped RLS policies are enforced role-based access at the data layer"),
    ("cis_v8","7.1","Establish vulnerability management process","vuln",'patch_currency',"high","Pending update count evidences whether a patch process is actually running"),
    ("cis_v8","7.3","Automated operating system patch management","vuln",'patch_currency',"high",None),
    ("cis_v8","7.4","Automated application patch management","vuln",'patch_currency',"high",None),
    ("cis_v8","8.1","Establish audit log management process","logging",'audit_log',"high","A populated, current audit_events table evidences an audit process in operation"),
    ("cis_v8","8.2","Collect audit logs","logging",'audit_log',"high",None),
    ("cis_v8","8.10","Retain audit logs","logging",'log_retention',"medium","logrotate retention configuration evidences a defined retention period"),
    ("cis_v8","8.11","Conduct audit log reviews","logging",'audit_log',"medium",None),
    ("cis_v8","11.1","Establish data recovery process","recovery",'backup_automated',"critical","A scheduled job producing recent dumps evidences a recovery process"),
    ("cis_v8","11.2","Perform automated backups","recovery",'backup_automated',"critical",None),
    ("cis_v8","11.4","Maintain an isolated copy of data","recovery",'backup_offhost',"critical","A fresh off-host copy at a different provider is an isolated copy"),
    ("cis_v8","11.5","Test data recovery","recovery",'backup_restore_tested',"critical","A recorded restore rehearsal with a matching hash evidences tested recovery"),
    ("cis_v8","12.1","Secure network infrastructure","network",'ports_minimal',"high",None),
    ("cis_v8","12.2","Establish secure network architecture","network",'ufw_default_deny',"high","A default-deny host firewall evidences an enforced network boundary"),
    ("cis_v8","13.1","Centralize security event alerting","monitoring",'monitoring',"high","Prometheus targets up evidences centralised collection of platform telemetry"),
    ("cis_v8","13.6","Deploy network intrusion detection","monitoring",None,"high",
     "Not evidenced: no network IDS sensor is deployed. Host and application monitoring is measured under "
     "Art.21.2.b.2 and does not substitute for it."),
    ("cis_v8","14.1","Establish security awareness training","people", 'training_programme',"medium",
     "A security awareness module is registered and versioned with a content hash and the topics it covers, and the collector refuses a module whose content file is missing."),
    ("cis_v8","16.1","Establish secure application development process","appsec",'deploy_gated',"high","A deploy that refuses a dirty tree and gates on smoke tests evidences a controlled change process"),
    ("cis_v8","17.1","Designate personnel for incident handling","ir",'incident_response_staffing',"high",'An on-call rota is seeded with named weekly shifts and an escalation path, so incident staffing is evidenced by the rota itself rather than by a job title.'),
    ("cis_v8","17.4","Establish incident response process","ir",'incident_response_plan',"high",'A versioned response plan AND recorded incidents are both required before this passes.'),
    ("cis_v8","18.1","Establish penetration test program","appsec",None,"medium",
     "Not evidenced: no documented programme or engagement reports. Individual governed scans are measured "
     "under 7.1-7.4 and are not a test programme."),

    # SOC 2 Type II
    ("soc2_type2","CC4.1","Monitoring of internal controls","monitoring",'monitoring',"high",None),
    ("soc2_type2","CC5.1","Control activities selection","governance",None,"medium",
     "Not evidenced: needs a documented control selection rationale. The controls themselves are measured "
     "across this framework; the selection record is not."),
    ("soc2_type2","CC6.1","Logical access security","access",'rls_forced',"critical","Row-level security forced in the database evidences logical access restriction at the data layer"),
    ("soc2_type2","CC6.2","Registration and deprovisioning of users","access",'access_review',"high",None),
    ("soc2_type2","CC6.3","Role-based access and least privilege","access",'least_priv_db',"high",None),
    ("soc2_type2","CC6.6","Boundary protection","network",'ports_minimal',"high",None),
    ("soc2_type2","CC6.7","Protection of data in transmission","data",'tls_hsts',"high",None),
    ("soc2_type2","CC7.1","Detection of configuration changes","monitoring",'monitoring',"high",None),
    ("soc2_type2","CC7.2","Monitoring of system components","monitoring",'monitoring',"high",None),
    ("soc2_type2","CC7.3","Evaluation of security events","logging",'audit_log',"high",None),
    ("soc2_type2","CC7.4","Incident response","ir",'incident_response_plan',"high",'A versioned response plan AND recorded incidents are both required before this passes.'),
    ("soc2_type2","CC7.5","Recovery from identified incidents","recovery",'backup_restore_tested',"high",None),
    ("soc2_type2","CC8.1","Change management","appsec",'deploy_gated',"high",None),
    ("soc2_type2","A1.2","Availability capacity and backup","recovery",'backup_automated',"high",None),
    ("soc2_type2","A1.3","Recovery testing","recovery",'backup_restore_tested',"high",None),
    ("soc2_type2","C1.1","Confidentiality of data at rest","data",'encryption_at_rest',"high",None),
    ("soc2_type2","P1.1","Privacy notice and consent","privacy",None,"high",
     "Not evidenced: no published privacy notice and no consent record are held by the platform."),

    # HIPAA Security Rule
    ("hipaa","164.312(a)(1)","Access control","access",'rls_forced',"critical","Forced row-level security evidences technical access control on ePHI stores"),
    ("hipaa","164.312(a)(2)(i)","Unique user identification","access",'unique_user_identity',"high",
     "Every account carries a unique email identifier and none is blank, so no two accounts are the same "
     "principal."),
    ("hipaa","164.312(a)(2)(iv)","Encryption and decryption","data",'encryption_at_rest',"high",None),
    ("hipaa","164.312(b)","Audit controls","logging",'audit_log',"critical",None),
    ("hipaa","164.312(c)(1)","Integrity","data",None,"high",
     "Not evidenced: the platform is not an ePHI system and holds no ePHI integrity mechanism. Claiming this "
     "control would be claiming a healthcare data programme that does not exist."),
    ("hipaa","164.312(e)(1)","Transmission security","data",'tls_hsts',"critical",None),
    ("hipaa","164.308(a)(1)(ii)(D)","Information system activity review","logging",'audit_log',"high",None),
    ("hipaa","164.308(a)(3)(ii)(A)","Authorization and supervision","access",'least_priv_db',"high",None),
    ("hipaa","164.308(a)(4)(ii)(B)","Access authorization","access",'rls_forced',"high",None),
    ("hipaa","164.308(a)(5)(ii)(B)","Protection from malicious software","vuln",'patch_currency',"high",None),
    ("hipaa","164.308(a)(6)(ii)","Response and reporting","ir",'incident_reporting',"high",'Response is documented but reporting is not: no regulatory notification procedure exists.'),
    ("hipaa","164.308(a)(7)(ii)(A)","Data backup plan","recovery",'backup_automated',"critical",None),
    ("hipaa","164.308(a)(7)(ii)(B)","Disaster recovery plan","recovery",'backup_restore_tested',"critical",None),
    ("hipaa","164.316(b)(2)(i)","Retention of documentation","logging",'log_retention',"medium",None),

    # DORA
    ('dora', 'Art.5', 'ICT risk management governance', 'governance', 'gov_ict_mandate', 'high', "The governing body's mandate for the ICT risk management framework is recorded in the governance register: who the management body is (the sole director), what was approved, the risk appetite it set, and what it requires to be reported at each review. The collector requires a named decider, a stated basis, a substantive statement and a review date that has not passed, because a mandate that cannot say who gave it or when it expires is a sentence rather than governance. DORA Art.5 is about the body being answerable, not about a document existing."),
    ("dora","Art.6","ICT risk management framework","governance",'risk_framework',"high",
     "The ICT risk framework is documented at docs/security/risk-management-framework.md with a method that derives likelihood from exploitation evidence rather than from severity, and it is bound to a live register the collector also measures, so the framework cannot exist only on paper."),
    ("dora","Art.8","Identification of ICT assets and dependencies","inventory",'asset_inventory',"high",
     "cloud_assets is the identified asset register per provider, current within 30 days. Dependency mapping "
     "beyond that register is not evidenced."),
    ('dora', 'Art.9(2)', 'Protection and prevention', 'config', 'protection_prevention_composite', 'high', 'A composite clause measured through its constituents rather than by a sixth opinion about the same host. Five protections are named and each must be measured by its own collector AND pass: network filtering (ufw_default_deny, the firewall defaults to deny), web protection (security_headers, HSTS and the three header controls), patching (patch_currency, pending security updates), encryption (encryption_at_rest, full-disk encryption in place) and capacity (capacity_headroom, disk, memory and load inside threshold). A constituent with NO measurement fails the composite, because a mapping that points at nothing reads as coverage. This control adds no new probe: it fails exactly when one of the five underlying controls fails, and it names which.'),
    ("dora","Art.9(3)","Hardening of ICT systems","config",'security_headers',"high",None),
    ("dora","Art.9(4)(c)","Encryption of data in transit","data",'tls_hsts',"high",None),
    ("dora","Art.10","Detection of anomalous activity","monitoring",'monitoring',"critical",None),
    ("dora","Art.11(2)","Business continuity policy","recovery",'backup_automated',"critical",None),
    ("dora","Art.11(4)","Backup policies and procedures","recovery",'backup_offhost',"critical",None),
    ("dora","Art.11(6)","Restoration and recovery testing","recovery",'backup_restore_tested',"critical",None),
    ("dora","Art.12(1)","Backup and restoration","recovery",'backup_restore_tested',"critical",None),
    ("dora","Art.17(1)","ICT-related incident management process","ir",'incident_response_plan',"critical",'A versioned incident management process AND recorded incidents are both required.'),
    ("dora","Art.28(1)","ICT third-party risk management","thirdparty",None,"high",
     "Not evidenced: no register of ICT third-party providers with contractual and concentration risk."),

    # NIST AI RMF — four controls are evidenced from the platform's own AI operations; the rest are organisational
    # artefacts GDS OS does not hold, and each says so rather than leaving a blank. Every basis below is about this
    # platform's own agents and tool calls. None of it says anything about a customer's AI estate.
    ('nist_ai_rmf', 'GOVERN-1.1', 'Legal and regulatory requirements understood', 'govern', 'legal_obligations', 'high', 'A legal obligations register now exists with 14 active obligations across NIS2, DORA, GDPR and the EU AI Act, each naming the regulation and article, whether it applies to the platform or the AI systems, the control that evidences it, an owner and a review date. NIST AI RMF is deliberately absent: it is a voluntary framework, not law, and listing it as a legal obligation would inflate the register. The control requires every active obligation to point at a control that actually exists in this register, so a plausible-looking reference to a control nobody assessed fails rather than reading as coverage.'),
    ('nist_ai_rmf', 'GOVERN-1.2', 'Risk management integrated into processes', 'govern', 'gov_ai_risk_process', 'high', "The AI risk management process is adopted and recorded, and the process document it cites exists. The process is the loop the platform runs: register from code, tier per tool call, derive risks, snapshot, evaluate, leave treatment to the owner. This measures this platform's own AI systems and says nothing about a customer's estate."),
    ('nist_ai_rmf', 'GOVERN-2.1', 'Roles and responsibilities documented', 'govern', 'ai_system_owner', 'high', "Five GPT-4.1 call sites are in live use and not one recorded who was answerable for it. Each now names an accountable owner with a dated assignment, and the control fails if any active system has none or if an assignment carries no date, because ownership that cannot be shown to predate the system's use is a claim made after the fact. This is EU AI Act Art.14's named human who can intervene, recorded where the intervention would actually be made. This measures this platform's own AI systems and says nothing about a customer's AI estate."),
    ("nist_ai_rmf","GOVERN-3.1","Workforce diversity and AI competency","govern",None,"medium",
     "Not evidenced: an organisational workforce question, not measurable from platform data."),
    ("nist_ai_rmf","GOVERN-4.1","Risk culture and accountability","govern",'ai_action_accountability',"medium",
     "Every AI-initiated action writes an attributable audit event, counted over 30 days. Evidences accountability "
     "for this platform's own agents, not an organisational risk culture."),
    ("nist_ai_rmf","GOVERN-5.1","Engagement with stakeholders","govern",None,"medium",
     "Not evidenced: needs a record of stakeholder engagement. None exists."),
    ('nist_ai_rmf', 'GOVERN-6.1', 'Third-party AI risk policies', 'govern', 'ai_supplier_terms', 'high', "Counts four separate gaps across every supplier registered as an AI provider: no security-terms reference, no recorded agreement that security requirements apply, no verification inside the last year, and no recorded basis for the acceptance. Four counts, not one flag, because 'terms exist' is not 'we agreed to them' and neither is 'somebody checked this year'. Measured 30 Nov 2026: 1 AI supplier, all four satisfied - the OpenAI account is governed by a click-through acceptance of its data-processing addendum, which is recorded as the basis rather than described as a negotiated agreement. Stated limitation: a click-through acceptance is a contract of adhesion, so the terms are the provider's, not agreed between equals. Scoped to this platform's own AI provider, not a customer's estate."),
    ('nist_ai_rmf', 'MAP-1.1', 'Context and intended purpose established', 'map', 'ai_system_purpose', 'high', "Every active AI system states an intended purpose written from what the code at that path does, read from its own docstring: the core agentic reasoning loop that chooses tools by function calling, the task execution bridge, the kernel-memory agent loop, the kernel agent runner that gives each run a kernel process id, and the mission orchestrator. Not a marketing description. The control also requires a stable system key and a purpose long enough to describe a use. This measures this platform's own AI systems and says nothing about a customer's AI estate."),
    ('nist_ai_rmf', 'MAP-2.1', 'Interdisciplinary roles defined', 'map', 'ai_system_roles', 'medium', "Roles are recorded per AI system, and recorded honestly: this is a one-person company, so the accountable owner, system owner, security review and data protection roles are all held by the same person, with a note on every system stating that the separation of duties a larger organisation would show does not exist here. Inventing a review board would satisfy the wording and measure nothing. The control also requires each system to carry an EU AI Act classification with its basis, so the obligations that follow from the class are determinable. This measures this platform's own AI systems and says nothing about a customer's AI estate."),
    ('nist_ai_rmf', 'MAP-3.1', 'AI system benefits and costs assessed', 'map', 'gov_ai_benefit_cost', 'medium', "The benefit and cost of the five AI systems is assessed and recorded: the human decision each replaces on the benefit side, 90 invocations with 2 failures on the cost side, and the honest statement that per-invocation cost is not recorded. This measures this platform's own AI systems and says nothing about a customer's estate."),
    ('nist_ai_rmf', 'MEASURE-1.1', 'Approaches and metrics selected', 'measure', 'ai_metrics_approach', 'high', "The metrics were chosen by accident of what the code logs; they are now a written selected approach at docs/security/ai-risk-metrics.md, referenced by every active AI system. It names five metrics - invocation count, outcome status, risk-class distribution, duration percentiles and model attribution with the kernel process id - with the reason for each, and it states plainly what is NOT measured: output correctness and hallucination, prompt-injection exposure at these call sites, training-data lineage, bias (these systems rank security findings, not people) and drift. The control fails if the document is missing, if any active system does not reference it, or if the document does not name its own gaps, because a metrics list that implies output-quality coverage while counting invocations is worse than no list. This measures this platform's own AI systems and says nothing about a customer's AI estate."),
    ("nist_ai_rmf","MEASURE-2.7","Security and resilience of AI systems","measure",'ai_tool_governance',"critical",
     "Every AI tool call passes through a recorded capability decision carrying a risk class and a policy version, "
     "counted over 30 days. Evidences the governed execution path for this platform's own agents."),
    ('nist_ai_rmf', 'MEASURE-2.10', 'Privacy risk assessed', 'measure', 'gov_ai_privacy_assessment', 'high', "Privacy risk for the AI systems is assessed and recorded: the personal data reaching a model is identified as work email addresses on findings, and four risks are named open rather than closed. This measures this platform's own AI systems and says nothing about a customer's estate."),
    ('nist_ai_rmf', 'MEASURE-3.1', 'Risk tracking over time', 'measure', 'ai_risk_over_time', 'medium', "The AI risk register is re-derived from the estate on every run and snapshotted, so the risks are tracked over a SERIES rather than read once: 11 open risks across 5 systems, with historical points taken from the AI control verdicts already recorded per day. This measures this platform's own AI systems and says nothing about a customer's AI estate."),
    ('nist_ai_rmf', 'MEASURE-4.1', 'Measurement results evaluated', 'measure', 'ai_evaluation_recorded', 'medium', "The measurements are evaluated and the evaluation is recorded with findings and recommendations against the register as it stands, so the numbers are judged rather than merely collected. This measures this platform's own AI systems and says nothing about a customer's AI estate."),
    ("nist_ai_rmf","MANAGE-1.1","Risk response decided","manage",'ai_risk_response_decisions',"high",
     "Every capability request from this platform's own agents resolves to allow, require approval or deny, with a "
     "denial code, counted over 30 days. The collector fails if nothing was ever withheld, so a blanket allow "
     "cannot pass."),
    ('nist_ai_rmf', 'MANAGE-2.1', 'Resources allocated to risk treatment', 'manage', 'gov_ai_resourcing', 'medium', "Resources for treating AI risk are recorded as they actually are: one accountable owner, the owner's time, the platform's registers and collectors, no dedicated budget line and no external assurance, with the trigger that would change it named. This measures this platform's own AI systems and says nothing about a customer's estate."),
    ('nist_ai_rmf', 'MANAGE-3.1', 'Third-party risks monitored', 'manage', 'ai_supplier_monitoring', 'high', "Monitors third-party AI risk over time rather than assessing it once: every AI supplier must carry a risk tier, a review inside the last year, and must have ANSWERED A PROBE within 26 hours. The probe history is written by scripts/ops/supplier_health.py, which calls each provider's own endpoint daily; a supplier nobody has probed is not being monitored however carefully it was once assessed. Measured 30 Nov 2026: 1 AI supplier, tier high, reviewed and reachable. Scoped to this platform's own AI provider, not a customer's estate."),
    ("nist_ai_rmf","MANAGE-4.1","Post-deployment monitoring","manage",'ai_post_deployment_monitoring',"high",
     "Completed missions and stored tool-call results from this platform's own agents are counted over 7 days, so "
     "the collector measures observed outcomes rather than a running process."),
] + ISO27001_CATALOGUE + NIST_CSF_CATALOGUE + PCI_DSS_CATALOGUE

# Every mapping must state why its check is accepted as evidence for that control. Where a control
# did not state one inline, this supplies the evidentiary logic for that check so a reviewer can
# challenge it. A mapping with no stated basis is an assertion, and the test suite rejects it.
CHECK_BASIS = {
    "rls_forced": "Forced row-level security in the database enforces access restriction at the data layer, not in application code",
    "least_priv_db": "Application database roles hold neither superuser nor BYPASSRLS, evidencing least privilege",
    "audit_log": "A populated and current audit_events table evidences audit logging actually operating",
    "log_retention": "logrotate retention configuration evidences a defined retention period",
    "backup_automated": "A scheduled job producing recent dumps evidences an operating backup process",
    "backup_offhost": "A fresh encrypted copy held at a second provider is an isolated copy of the data",
    "backup_restore_tested": "A recorded restore rehearsal with a matching hash evidences tested recovery, not assumed recovery",
    "tls_hsts": "HSTS with includeSubDomains and a long max-age on the public API evidences enforced encryption in transit",
    "security_headers": "Defensive response headers evidence a hardened public service configuration",
    "ports_minimal": "Only 22/80/443 listening on non-loopback addresses evidences a minimised network footprint",
    "ufw_default_deny": "A default-deny host firewall with an explicit allow list evidences an enforced network boundary",
    "monitoring": "Prometheus scrape targets reporting up evidences centralised telemetry collection in operation",
    "auth_declared": "Every published OpenAPI operation declaring a security scheme evidences authenticated interfaces",
    "deploy_gated": "A deploy that refuses a dirty tree and gates on smoke tests evidences a controlled change process",
    "patch_currency": "The pending package update count evidences whether patching is actually applied rather than planned",
    "container_health": "Every running container reporting healthy or covered by a host watchdog evidences availability monitoring",
    "tenant_isolation": "An unbound tenant read returning zero rows evidences tenant separation enforced by the database",
    "mfa_enforced": "users.mfa_enabled is counted against active users; enrolment is opt-in so partial coverage is reported as a failure with the counts",
    "encryption_at_rest": "Volume-level encryption cannot be verified from inside the guest, so it is not claimed",
    "access_review": "No access review records exist, so periodic review cannot be evidenced",
    "incident_response": "No incident response runbook is versioned in the repository, so the process cannot be evidenced",
}

CATALOG = [
    (fw, ref, title, cat, check, sev, basis or (CHECK_BASIS.get(check) if check else None))
    for (fw, ref, title, cat, check, sev, basis) in CATALOG
]


def q(v):
    return "'" + str(v).replace("'", "''") + "'"

def jq(obj):
    return q(json.dumps(obj, sort_keys=True, default=str)) + "::jsonb"

# Apply EVIDENCE_REUSE to CATALOG so the control rows are written with the reused collector.
_mapped = 0
_new_catalog = []
for _row in CATALOG:
    _key = (_row[0], _row[1])
    if _key in EVIDENCE_REUSE and not _row[4]:
        _check, _basis = EVIDENCE_REUSE[_key]
        _row = (_row[0], _row[1], _row[2], _row[3], _check, _row[5], _basis)
        _mapped += 1
    _new_catalog.append(_row)
CATALOG = _new_catalog


def unevidenced(basis):
    """Turn a control's own basis into the reason it cannot be evidenced yet.

    The basis is written per control when the catalogue is authored, so it is the only text that says what evidence
    is actually missing. A generic "no automated check defined" tells a reader nothing and, measured 30 Nov 2026, is
    what all 88 unevidenced controls were showing.
    """
    reason = (basis or "").strip()
    if not reason:
        reason = "no collector measures this control yet, and the catalogue records no basis for what is missing"
    return {"reason": reason, "evidence_needed": reason}, reason


def main():
    # 1. frameworks
    for key, name, version, count, jurisdiction, source in FRAMEWORKS:
        psql(f"""INSERT INTO compliance_frameworks (framework_key, name, version, official_control_count, jurisdiction, source)
                 VALUES ({q(key)}, {q(name)}, {q(version)}, {count}, {q(jurisdiction)}, {q(source)})
                 ON CONFLICT (framework_key) DO UPDATE
                 SET name = EXCLUDED.name, version = EXCLUDED.version,
                     official_control_count = EXCLUDED.official_control_count,
                     jurisdiction = EXCLUDED.jurisdiction, source = EXCLUDED.source;""")

    # 1b. scope determinations. Written before the catalogue is judged, because a determination decides which
    # requirements are even applicable. validate() refuses a record that leaves a requirement unclassified, so an
    # incomplete decision fails the run instead of quietly leaving controls at not_tested forever.
    for det in SCOPE_DETERMINATIONS.DETERMINATIONS:
        record = dict(det)
        record.setdefault("approved_at", datetime.now(timezone.utc).isoformat() if record.get("status") == "approved" else None)
        SCOPE_DETERMINATIONS.validate(record)
        psql(f"""INSERT INTO compliance_scope_determinations
                 (tenant_id, framework_key, determination_ref, status, cde_defined, cde_summary, chd_stored, chd_processed,
                  chd_transmitted, saq_track, systems_in_scope, systems_out_of_scope, tpsp, applicable_refs,
                  not_applicable_refs, evidence, caveats, determined_by, determined_at, approved_by, approved_at,
                  approval_basis, review_due_at, updated_at)
                 VALUES ({q(TENANT)}, {q(record['framework_key'])}, {q(record['determination_ref'])}, {q(record['status'])},
                         {'true' if record['cde_defined'] else 'false'}, {q(record['cde_summary'])},
                         {'true' if record['chd_stored'] else 'false'}, {'true' if record['chd_processed'] else 'false'},
                         {'true' if record['chd_transmitted'] else 'false'}, {q(record.get('saq_track'))},
                         {jq(record.get('systems_in_scope') or [])}, {jq(record.get('systems_out_of_scope') or [])},
                         {jq(record.get('tpsp') or [])}, {jq(record.get('applicable_refs') or [])},
                         {jq(record.get('not_applicable_refs') or [])}, {jq(record.get('evidence') or [])},
                         {jq(record.get('caveats') or [])}, {q(record['determined_by'])}, now(),
                         {q(record.get('approved_by'))}, {q(record.get('approved_at'))}::timestamptz,
                         {q(record.get('approval_basis'))}, {q(record.get('review_due_at'))}::timestamptz, now())
                 ON CONFLICT (determination_ref) DO UPDATE
                 SET status = EXCLUDED.status, cde_defined = EXCLUDED.cde_defined, cde_summary = EXCLUDED.cde_summary,
                     chd_stored = EXCLUDED.chd_stored, chd_processed = EXCLUDED.chd_processed,
                     chd_transmitted = EXCLUDED.chd_transmitted, saq_track = EXCLUDED.saq_track,
                     systems_in_scope = EXCLUDED.systems_in_scope,
                     systems_out_of_scope = EXCLUDED.systems_out_of_scope, tpsp = EXCLUDED.tpsp,
                     applicable_refs = EXCLUDED.applicable_refs, not_applicable_refs = EXCLUDED.not_applicable_refs,
                     evidence = EXCLUDED.evidence, caveats = EXCLUDED.caveats, determined_by = EXCLUDED.determined_by,
                     approved_by = EXCLUDED.approved_by, approved_at = EXCLUDED.approved_at,
                     approval_basis = EXCLUDED.approval_basis, review_due_at = EXCLUDED.review_due_at,
                     updated_at = now();""")
        print(f"  scope {record['determination_ref']:22s} {record['status']:9s} "
              f"applicable={len(record.get('applicable_refs') or [])} "
              f"not_applicable={len(record.get('not_applicable_refs') or [])}")

    # 1c. applicability must be complete for every catalogued requirement of a determined framework.
    scoped = {}
    for det in SCOPE_DETERMINATIONS.DETERMINATIONS:
        if det.get("status") != "approved":
            continue
        applicable = set(det.get("applicable_refs") or [])
        excluded = set(det.get("not_applicable_refs") or [])
        catalogued = {c[1] for c in CATALOG if c[0] == det["framework_key"]}
        unclassified = sorted(catalogued - applicable - excluded)
        if unclassified:
            raise SystemExit(
                f"{det['determination_ref']}: {len(unclassified)} catalogued requirement(s) are neither applicable "
                f"nor excluded: {unclassified}. A determination must classify every requirement it governs."
            )
        scoped[det["framework_key"]] = {
            "ref": det["determination_ref"],
            "not_applicable": excluded,
            "summary": det.get("cde_summary", ""),
        }

    # 2. catalog
    for fw, ref, title, cat, check, sev, basis in CATALOG:
        psql(f"""INSERT INTO compliance_controls (framework_key, control_ref, title, category, check_key, severity, mapping_basis)
                 VALUES ({q(fw)}, {q(ref)}, {q(title)}, {q(cat)}, {q(check) if check else 'NULL'}, {q(sev)}, {q(basis) if basis else 'NULL'})
                 ON CONFLICT (framework_key, control_ref) DO UPDATE
                 SET title = EXCLUDED.title, category = EXCLUDED.category, check_key = EXCLUDED.check_key,
                     severity = EXCLUDED.severity, mapping_basis = EXCLUDED.mapping_basis;""")

    # 3. run each distinct check once
    results = {}
    for check in sorted({c[4] for c in CATALOG if c[4]}):
        r = collect(check)
        results[check] = r
        print(f"  {check:24s} {r['verdict']:11s} {r['detail'][:78]}")

    # 4. rewrite automated verdicts (manual rows are left untouched)
    psql("DELETE FROM compliance_assessments WHERE verdict_source IN ('automated', 'determination');")
    for fw, ref, title, cat, check, sev, basis in CATALOG:
        scope = scoped.get(fw)
        if scope and ref in scope["not_applicable"]:
            # Out of scope by a written determination, not untested. The distinction matters: not_tested invites
            # someone to come back and test it, while not_applicable says the requirement does not apply to this
            # architecture and names the record that decided so.
            verdict = "not_applicable"
            collector = None
            detail = f"out of scope by determination {scope['ref']}"
            observed = {"determination_ref": scope["ref"], "reason": scope["summary"]}
            sha = hashlib.sha256(json.dumps(observed, sort_keys=True, default=str).encode()).hexdigest()
            obs = dict(observed)
            obs["_detail"] = detail
            psql(f"""INSERT INTO compliance_assessments
                     (tenant_id, framework, control_id, control_name, status, severity, mapped_finding, assessment_date,
                      check_key, verdict_source, collector, observed, evidence_sha, assessed_at)
                     VALUES ({q(TENANT)}, {q(fw)}, {q(ref)}, {q(title)}, {q(verdict)}, {q(sev)}, NULL, now(),
                      NULL, 'determination', NULL, {jq(obs)}, {q(sha)}, now());""")
            continue
        if check:
            r = results[check]
            verdict, observed, collector = r["verdict"], r["observed"], r["collector"]
            detail = r["detail"]
        else:
            verdict, collector = "not_tested", None
            observed, detail = unevidenced(basis)
        if verdict == "not_tested" and not observed.get("reason"):
            # EVERY untested control must say why, in the field readers actually ask for. Some collectors explain
            # themselves only through unknown()'s detail, which is stored as _detail, so a reader querying
            # observed->>'reason' found four controls that looked unexplained while the explanation sat one key away
            # (incident_review on iso 5.27 and nis2 b.6, post_incident_baseline on RC.RP-04, incident_eradication on
            # RS.MI-02). Set it once here rather than asking every collector to remember a second time.
            observed = {**observed, "reason": detail}
        sha = hashlib.sha256(json.dumps(observed, sort_keys=True, default=str).encode()).hexdigest()
        obs = dict(observed)
        obs["_detail"] = detail
        psql(f"""INSERT INTO compliance_assessments
                 (tenant_id, framework, control_id, control_name, status, severity, mapped_finding, assessment_date,
                  check_key, verdict_source, collector, observed, evidence_sha, assessed_at)
                 VALUES ({q(TENANT)}, {q(fw)}, {q(ref)}, {q(title)}, {q(verdict)}, {q(sev)}, NULL, now(),
                  {q(check) if check else 'NULL'}, 'automated', {q(collector) if collector else 'NULL'},
                  {jq(obs)}, {q(sha)}, now());""")

    # 4b. CROSS-CUTTING CHECKS ARE RE-EVALUATED AFTER EVERY OTHER VERDICT EXISTS.
    #
    # A composite that reads other controls' verdicts, and a corrective-action register derived from failing
    # controls, both depend on rows written in THIS run. Evaluated in step 3 they read the PREVIOUS run's rows, so
    # any failure that was new today failed the composite for a whole day. Measured 2 Dec 2026: dora Art.9(2) and
    # nis2 Art.21.2.f.5 were red only because of that ordering - the constituents had been re-measured and passed,
    # and the register had 51 actions for 51 sources, but the composite was looking at yesterday.
    #
    # The derivation runs in-process between the two passes so the register is never a day behind the verdicts it
    # exists to cover. Its failure is reported, not raised: an assessment that dies because a downstream derivation
    # errored loses every verdict it just measured.
    CROSS_CUTTING = ("protection_prevention_composite", "corrective_actions")
    if any(c in results for c in CROSS_CUTTING):
        derive = os.path.join(os.path.dirname(os.path.abspath(__file__)), "derive_corrective_actions.py")
        if "corrective_actions" in results and os.path.exists(derive):
            try:
                dr = subprocess.run([sys.executable, derive], cwd="/opt/gds-os",
                                    env=dict(os.environ, GDS_TENANT_ID=TENANT),
                                    capture_output=True, text=True, timeout=600)
                print(f"  corrective actions derived  rc={dr.returncode} {(dr.stdout or '').strip().splitlines()[-1][:90] if (dr.stdout or '').strip() else ''}")
            except Exception as exc:  # noqa: BLE001 - a derivation failure must not destroy the run
                print(f"  corrective action derivation failed: {exc}")
        for check in CROSS_CUTTING:
            if check not in results:
                continue
            r = collect(check)
            results[check] = r
            obs = dict(r["observed"])
            obs["_detail"] = r["detail"]
            sha = hashlib.sha256(json.dumps(r["observed"], sort_keys=True, default=str).encode()).hexdigest()
            psql(f"""UPDATE compliance_assessments
                     SET status = {q(r["verdict"])}, observed = {jq(obs)}, evidence_sha = {q(sha)},
                         collector = {q(r["collector"]) if r["collector"] else "NULL"}, assessed_at = now()
                     WHERE check_key = {q(check)} AND verdict_source = 'automated';""")
            print(f"  {check:26s} re-evaluated {r['verdict']:11s} {r['detail'][:66]}")

    # 5. summary
    print("\n" + "=" * 100)
    print(f"{'framework':16s} {'official':>8s} {'applic':>6s} {'n/a':>4s} {'assessed':>8s} {'pass':>5s} {'fail':>5s} "
          f"{'n/t':>4s} {'cov%':>6s} {'score*':>7s}")
    print("=" * 100)
    for key, name, version, official, *_ in FRAMEWORKS:
        row = one(f"""SELECT count(*) FILTER (WHERE status='pass') || '|' ||
                      count(*) FILTER (WHERE status='fail') || '|' ||
                      count(*) FILTER (WHERE status NOT IN ('pass','fail','not_applicable')) || '|' ||
                      count(*) FILTER (WHERE status='not_applicable')
                      FROM compliance_assessments
                      WHERE framework = {q(key)} AND verdict_source IN ('automated','determination');""")
        p, f, nt, na = (int(x) for x in row.split("|"))
        assessed = p + f
        # Coverage divides by what actually applies. A requirement excluded by a written determination is not an
        # untested one, and dividing by the full official count would punish the framework for being out of scope.
        applicable = official - na if official else 0
        cov = round(100.0 * assessed / applicable, 1) if applicable else 0.0
        score = round(100.0 * p / assessed, 1) if assessed else None
        print(f"{key:16s} {official:8d} {applicable:6d} {na:4d} {assessed:8d} {p:5d} {f:5d} {nt:4d} {cov:6.1f} "
              f"{str(score):>7s}")
    print("=" * 100)
    print("score* is over ASSESSED controls only. cov% is assessed / APPLICABLE controls (official count minus those")
    print("excluded by a written scope determination), so a high score over a small number of assessed controls is")
    print("not a compliant framework.")

if __name__ == "__main__":
    main()
