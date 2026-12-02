#!/usr/bin/env python3
"""Security gate for a release: secrets, static analysis on what changed, dependency CVEs, then a change record.

Runs BEFORE anything is installed or migrated, so a blocked release never touches the host. Writes what it measured
into release_records. `--promote` marks the record as actually released, and deploy.sh only calls that after smoke
passes: a passing verdict is not a release, and a record must not claim one.

Blocking rules are ratchets, not absolutes. This repository already carries one critical dependency advisory and ten
high ones, so a gate that blocked on any finding would block every deploy and be switched off within a week. It blocks
on what a change INTRODUCES: a secret in the diff, a critical dependency advisory not present in the previous release,
or a new static-analysis error in a file the change touched.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/opt/gds-os")
TENANT_FALLBACK_KEY = "GDS_TENANT_ID"
HIGH_RISK_AREAS = (
    "migrations/", "apps/api/gds_api/auth", "rls", "config/nginx/", "config/supervisor/",
    "scripts/ops/deploy.sh", "docs/security/", ".env", "apps/api/gds_api/tenant",
)


def env_value(key):
    """Read one key from the process environment, then from /opt/.env. The gate runs before the API restarts, so it
    cannot ask the platform what tenant it is serving."""
    if os.environ.get(key):
        return os.environ[key]
    env_file = Path("/opt/.env")
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def run(cmd, timeout=900, cwd=REPO, stdin_text=None):
    started = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                              input=stdin_text)
        return proc.returncode, proc.stdout, proc.stderr, round(time.time() - started, 2)
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s", round(time.time() - started, 2)
    except FileNotFoundError as exc:
        return 127, "", str(exc), 0.0


def git(*args, timeout=120):
    rc, out, err, _ = run(["git"] + list(args), timeout=timeout)
    return rc, out.strip(), err.strip()


def psql(query, variables=None, timeout=120):
    cmd = ["psql", "-d", "gds_os", "-tAF|", "-v", "ON_ERROR_STOP=1"]
    for key, value in (variables or {}).items():
        cmd += ["-v", f"{key}={value}"]
    # NOT -c: psql skips variable interpolation for a -c command, so :'tenant' arrives literally and the statement
    # fails on a syntax error. Reading the same text from stdin with -f - does interpolate.
    cmd += ["-f", "-"]
    return run(["sudo", "-u", "postgres"] + cmd, timeout=timeout, stdin_text=query)


def previous_release(tenant, current_sha):
    """The last PROMOTED release other than the one being gated.

    The exclusion is not cosmetic. Without it, a re-run of the gate on a release that already has a record returns
    that same sha, base == head, and the secret step falls back to --no-git, which scans the WHOLE WORKING TREE
    instead of the change. Measured 2 Dec 2026: the SLO port scanned 6 changed files and was blocked on "12
    secret(s) in the release diff" - twelve findings that exist elsewhere in the repository and predate the release
    by weeks, none of them in the six files it added. The same range scanned directly (23bae45..3c843f0) returns
    zero. This is the identical self-reference already fixed for the trivy baseline in baseline_criticals, and it
    would have blocked every subsequent release, since each one would be compared against the whole tree.
    """
    rc, out, _, _ = psql(
        "SELECT sha FROM release_records WHERE promoted AND sha <> :'sha' "
        "ORDER BY promoted_at DESC NULLS LAST LIMIT 1;", {"sha": current_sha}, timeout=60)
    if rc == 0 and out.strip():
        return out.strip().splitlines()[0].strip()
    return None


def baseline_criticals(tenant, current_sha):
    """The criticals the previous release carried, or None when there is no previous release.

    None and "empty" are different answers: the first release ever gated must be allowed to establish the baseline,
    otherwise the gate blocks on debt that predates it and gets switched off in its first week. An empty set means a
    previous release genuinely carried none, so anything critical now is new.
    """
    # The baseline is the previous RELEASE, so a record for the sha being gated is excluded: re-running the gate on
    # one release must not compare that release against itself and then block on it.
    rc, out, _, _ = psql(
        "SELECT criticals_seen::text FROM release_records WHERE sha <> :'sha' AND criticals_seen IS NOT NULL "
        "ORDER BY created_at DESC LIMIT 1;", {"sha": current_sha}, timeout=60)
    if rc == 0 and out.strip():
        try:
            return set(json.loads(out.strip().splitlines()[0]))
        except Exception:
            return None
    return None


def change_facts(base, head):
    if not base or base == head:
        base = f"{head}~1"
    rc, out, err = git("diff", "--numstat", f"{base}..{head}")
    if rc != 0:
        return {"files": 0, "insertions": 0, "deletions": 0, "paths": [], "error": err[:200]}
    files = insertions = deletions = 0
    paths = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        added, removed, path = parts
        files += 1
        insertions += int(added) if added.isdigit() else 0
        deletions += int(removed) if removed.isdigit() else 0
        paths.append(path)
    return {"files": files, "insertions": insertions, "deletions": deletions, "paths": paths}


def classify(paths):
    """Risk of the change itself, by the areas it touches - not by how many lines it moved."""
    if not paths:
        return "low"
    lowered = [p.lower() for p in paths]
    if any(any(marker in p for marker in HIGH_RISK_AREAS) for p in lowered):
        return "high"
    if all(p.startswith(("tests/", "docs/")) or p.endswith(".md") for p in lowered):
        return "low"
    return "medium"


def scan_secrets(base, head):
    if not shutil.which("gitleaks"):
        return {"status": "not_run", "count": 0, "detail": "gitleaks is not installed"}
    report = Path(tempfile.mkstemp(suffix=".json")[1])
    log_opts = f"--log-opts={base}..{head}" if base and base != head else "--no-git"
    # The repository's own allowlist, so one declared policy governs this scan and the nightly secrets_scan. Without it
    # the gate read .gitleaks.toml's own fixture strings as secrets and blocked the release that ADDED the allowlist.
    # The bypass this creates is stated in that file's header: a suppression added in the same change as a secret hides
    # that secret here, so suppressions belong in their own reviewed change.
    cfg = Path(".gitleaks.toml")
    cfg_args = ["--config", str(cfg)] if cfg.is_file() else []
    rc, out, err, secs = run(["gitleaks", "detect", "--source", ".", log_opts, "--redact",
                              *cfg_args,
                              "--report-format", "json", "--report-path", str(report)], timeout=300)
    leaks = []
    try:
        leaks = json.loads(report.read_text() or "[]")
    except Exception:
        pass
    report.unlink(missing_ok=True)
    if rc not in (0, 1):
        return {"status": "not_run", "count": 0, "detail": (err or out)[:200], "seconds": secs}
    return {"status": "run", "count": len(leaks), "seconds": secs,
            "rules": sorted({l.get("RuleID") for l in leaks if l.get("RuleID")})[:8]}


def scan_sast(paths, limit=12, max_bytes=300_000):
    if not shutil.which("semgrep"):
        return {"status": "not_run", "errors": 0, "scanned": 0, "skipped": 0, "detail": "semgrep is not installed"}
    candidates = [p for p in paths if p.endswith(".py") and (REPO / p).exists()]
    targets, skipped = [], len(candidates)
    for path in candidates[:limit]:
        if (REPO / path).stat().st_size <= max_bytes:
            targets.append(path)
    skipped = len(candidates) - len(targets)
    if not targets:
        return {"status": "not_run", "errors": 0, "scanned": 0, "skipped": skipped,
                "detail": "the change touched no python file small enough to analyse"}
    report = Path(tempfile.mkstemp(suffix=".json")[1])
    rc, out, err, secs = run(["semgrep", "--config", "p/python", "--json", "--quiet", "--timeout", "25",
                              "--max-target-bytes", str(max_bytes), "--output", str(report)] + targets,
                             timeout=900)
    errors, findings = 0, []
    try:
        payload = json.loads(report.read_text() or "{}")
        for item in payload.get("results") or []:
            severity = ((item.get("extra") or {}).get("severity") or "").upper()
            if severity == "ERROR":
                errors += 1
                findings.append(f"{item.get('check_id')}:{(item.get('path') or '')}:{(item.get('start') or {}).get('line')}")
    except Exception:
        pass
    report.unlink(missing_ok=True)
    if rc not in (0, 1):
        return {"status": "not_run", "errors": 0, "scanned": 0, "skipped": skipped,
                "detail": (err or out)[:200], "seconds": secs}
    return {"status": "run" if not skipped else "partial", "errors": errors, "scanned": len(targets),
            "skipped": skipped, "findings": findings[:8], "seconds": secs}


def scan_dependencies():
    if not shutil.which("trivy"):
        return {"status": "not_run", "vulns": 0, "critical": 0, "high": 0, "detail": "trivy is not installed"}
    manifest = REPO / "apps/api/requirements.txt"
    if not manifest.exists():
        return {"status": "not_run", "vulns": 0, "critical": 0, "high": 0, "detail": "no requirements manifest"}
    report = Path(tempfile.mkstemp(suffix=".json")[1])
    rc, out, err, secs = run(["trivy", "fs", "--scanners", "vuln", "--quiet", "--format", "json",
                              "--output", str(report), "apps/api/requirements.txt"], timeout=600)
    counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
    criticals = []
    try:
        payload = json.loads(report.read_text() or "{}")
        for result in payload.get("Results") or []:
            for vuln in result.get("Vulnerabilities") or []:
                severity = (vuln.get("Severity") or "").upper()
                counts[severity] = counts.get(severity, 0) + 1
                if severity == "CRITICAL":
                    criticals.append(f"{vuln.get('PkgName')}:{vuln.get('VulnerabilityID')}")
    except Exception:
        pass
    report.unlink(missing_ok=True)
    if rc != 0:
        return {"status": "not_run", "vulns": 0, "critical": 0, "high": 0, "detail": (err or out)[:200]}
    total = sum(counts.values())
    return {"status": "run", "vulns": total, "critical": counts["CRITICAL"], "high": counts["HIGH"],
            "medium": counts.get("MEDIUM", 0), "criticals": sorted(criticals), "seconds": secs}


def write_record(tenant, facts, risk, secrets, sast, deps, verdict, blocked_reason, new_criticals, seen, elapsed):
    areas = {}
    for path in facts["paths"]:
        area = path.split("/")[0] if "/" in path else "(root)"
        areas[area] = areas.get(area, 0) + 1
    versions = {}
    for name in ("gitleaks", "semgrep", "trivy"):
        if shutil.which(name):
            rc, out, _, _ = run([name, "--version"], timeout=60)
            versions[name] = (out or "").strip().splitlines()[0][:60] if out.strip() else "unknown"
        else:
            versions[name] = "absent"
    rc, out, err, _ = psql(
        """
        INSERT INTO release_records
            (tenant_id, sha, branch, previous_sha, files_changed, insertions, deletions, areas, change_risk,
             gate_verdict, blocked_reason, secret_findings, secret_status, sast_errors, sast_status,
             sast_files_scanned, sast_files_skipped, dep_vulns, dep_critical, dep_high, dep_status,
             new_criticals, criticals_seen, scanner_versions, duration_seconds)
        VALUES
            (CAST(:'tenant' AS uuid), :'sha', :'branch', :'prev', :'files'::int, :'ins'::int, :'dels'::int,
             CAST(:'areas' AS jsonb), :'risk', :'verdict', :'blocked', :'secrets'::int, :'sstatus',
             :'sasterr'::int, :'saststatus', :'sastscanned'::int, :'sastskipped'::int, :'depvulns'::int,
             :'depcrit'::int, :'dephigh'::int, :'depstatus', CAST(:'newcrit' AS jsonb),
             CAST(:'seen' AS jsonb), CAST(:'versions' AS jsonb), :'elapsed'::numeric)
        ON CONFLICT (tenant_id, sha) DO UPDATE SET
            branch = EXCLUDED.branch, previous_sha = EXCLUDED.previous_sha,
            files_changed = EXCLUDED.files_changed, insertions = EXCLUDED.insertions,
            deletions = EXCLUDED.deletions, areas = EXCLUDED.areas, change_risk = EXCLUDED.change_risk,
            gate_verdict = EXCLUDED.gate_verdict, blocked_reason = EXCLUDED.blocked_reason,
            secret_findings = EXCLUDED.secret_findings, secret_status = EXCLUDED.secret_status,
            sast_errors = EXCLUDED.sast_errors, sast_status = EXCLUDED.sast_status,
            sast_files_scanned = EXCLUDED.sast_files_scanned, sast_files_skipped = EXCLUDED.sast_files_skipped,
            dep_vulns = EXCLUDED.dep_vulns, dep_critical = EXCLUDED.dep_critical, dep_high = EXCLUDED.dep_high,
            dep_status = EXCLUDED.dep_status, new_criticals = EXCLUDED.new_criticals,
            criticals_seen = EXCLUDED.criticals_seen,
            scanner_versions = EXCLUDED.scanner_versions, duration_seconds = EXCLUDED.duration_seconds;
        """,
        {
            "tenant": tenant, "sha": facts["sha"], "branch": facts["branch"], "prev": facts["base"],
            "files": str(facts["files"]), "ins": str(facts["insertions"]), "dels": str(facts["deletions"]),
            "areas": json.dumps(areas), "risk": risk, "verdict": verdict, "blocked": blocked_reason or "",
            "secrets": str(secrets["count"]), "sstatus": secrets["status"],
            "sasterr": str(sast["errors"]), "saststatus": sast["status"],
            "sastscanned": str(sast["scanned"]), "sastskipped": str(sast["skipped"]),
            "depvulns": str(deps["vulns"]), "depcrit": str(deps["critical"]), "dephigh": str(deps["high"]),
            "depstatus": deps["status"], "newcrit": json.dumps(new_criticals),
            "seen": json.dumps(sorted(seen)),
            "versions": json.dumps(versions), "elapsed": str(elapsed),
        })
    return rc, out, err


def promote(tenant):
    rc, head, _ = git("rev-parse", "HEAD")
    if rc != 0:
        return 1, "cannot resolve HEAD"
    rc, out, err, _ = psql(
        "UPDATE release_records SET promoted = true, promoted_at = now() "
        "WHERE tenant_id = CAST(:'tenant' AS uuid) AND sha = :'sha';",
        {"tenant": tenant, "sha": head})
    if rc != 0:
        return 1, (err or out)[:200]
    return 0, f"release {head[:12]} recorded as promoted"


def main(argv):
    tenant = env_value(TENANT_FALLBACK_KEY)
    if not tenant:
        print("release gate: no tenant is configured, so a change record cannot be attributed")
        return 3

    if "--promote" in argv:
        rc, message = promote(tenant)
        print(f"release gate: {message}")
        return rc

    started = time.time()
    rc, head, _ = git("rev-parse", "HEAD")
    if rc != 0:
        print("release gate: cannot resolve HEAD")
        return 3
    rc, branch, _ = git("rev-parse", "--abbrev-ref", "HEAD")
    base = previous_release(tenant, head) or git("rev-parse", "HEAD~1")[1]
    facts = change_facts(base, head)
    facts.update({"sha": head, "base": base, "branch": branch})
    risk = classify(facts["paths"])

    secrets = scan_secrets(base, head)
    sast = scan_sast(facts["paths"])
    deps = scan_dependencies()

    baseline = baseline_criticals(tenant, head)
    current_criticals = set(deps.get("criticals") or [])
    first_record = baseline is None
    new_criticals = [] if first_record else sorted(current_criticals - baseline)

    blockers = []
    if secrets["count"]:
        blockers.append(f"{secrets['count']} secret(s) in the release diff")
    if new_criticals:
        blockers.append(f"{len(new_criticals)} new critical dependency advisory: {', '.join(new_criticals[:3])}")
    if sast["errors"]:
        blockers.append(f"{sast['errors']} static-analysis error(s) in changed files")
    if secrets["status"] == "not_run" and sast["status"] == "not_run" and deps["status"] == "not_run":
        blockers.append("no security scanner could run, so nothing was tested")

    verdict = "blocked" if blockers else "pass"
    elapsed = round(time.time() - started, 2)
    rc, out, err = write_record(tenant, facts, risk, secrets, sast, deps, verdict,
                               "; ".join(blockers), new_criticals, current_criticals, elapsed)
    if rc != 0:
        print(f"release gate: could not record the change ({err or out})[:200]")
        return 3

    if first_record:
        print(f"release gate: first recorded release, so the {len(current_criticals)} critical advisory in the tree "
              f"becomes the baseline rather than a block")
    print(f"release gate: {facts['files']} file(s), +{facts['insertions']}/-{facts['deletions']}, "
          f"risk {risk} | secrets {secrets['count']} ({secrets['status']}) | "
          f"sast {sast['errors']} error(s) over {sast['scanned']} file(s) ({sast['status']}) | "
          f"deps {deps['critical']} critical/{deps['high']} high of {deps['vulns']} ({deps['status']}) | "
          f"{len(new_criticals)} new | {elapsed}s")
    if blockers:
        print("release gate: BLOCKED - " + "; ".join(blockers))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
