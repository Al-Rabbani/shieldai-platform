#!/usr/bin/env python3
"""Apply pending SQL migrations in version order and record them.

Replaces hand-applied SQL. A migration already in schema_migrations is skipped,
so the runner is safe to call on every deploy. Files are checksummed: a changed
file that was already applied is an error, because silently reapplying edited SQL
is how a schema drifts away from what was recorded.
"""
from __future__ import annotations
import hashlib, os, subprocess, sys, time
from pathlib import Path

MIGRATION_DIR = Path("/opt/gds-os/migrations/security_isolation")
# The directory a migration is easy to drop a file into by mistake. Anything here is refused loudly, because the
# runner does not read it: a misfiled migration was deployed as success and its column never existed (22 Nov 2026).
STRAY_DIR = Path("/opt/gds-os/migrations")
DB = os.environ.get("PGDATABASE", "gds_os")


def find_misfiled(stray_dir: Path, migration_dir: Path) -> list[str]:
    """SQL sitting beside the runner's directory instead of inside it."""
    if not stray_dir.is_dir():
        return []
    inside = {p.name for p in migration_dir.glob("*.sql")}
    return sorted(p.name for p in stray_dir.glob("*.sql") if p.name not in inside)


def duplicate_versions(files: list[Path]) -> dict[str, list[str]]:
    """A migration is identified by its numeric prefix, so two files sharing one number means the second is skipped
    as already applied, silently."""
    seen: dict[str, list[str]] = {}
    for f in files:
        seen.setdefault(f.name.split("_", 1)[0], []).append(f.name)
    return {v: names for v, names in seen.items() if len(names) > 1}

def psql(sql: str, *, tuples_only: bool = False) -> str:
    """Run SQL through stdin, not -c.

    A migration is a SCRIPT. `psql -c` refuses psql meta-commands, and two files in this directory already use
    `\set ON_ERROR_STOP on` (001, 002), so a runner that pipes through -c cannot apply its own directory: it dies
    with `syntax error at or near "\"` and the message points at the SQL rather than at the runner. Reading the
    script from stdin is what psql expects and handles both plain statements and meta-commands.
    """
    cmd = ["sudo", "-u", "postgres", "psql", "-d", DB, "-v", "ON_ERROR_STOP=1", "-X", "-q"]
    if tuples_only:
        cmd.append("-tA")
    cmd += ["-f", "-"]
    r = subprocess.run(cmd, input=sql, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:400])
    return r.stdout.strip()

# The tables the FIRST migrations in this directory alter rather than create. They come from the base schema, which
# was applied by hand before this runner existed and which the repository cannot reproduce: measured 23 Dec 2026, a
# database created empty and migrated in order applies 44 of 130 files and stops at 001 on `security_findings`.
# The reinstall path is dump-then-migrate, so this check exists to make the wrong order fail with a sentence instead
# of a psql error that reads like a broken migration.
BASE_SCHEMA_TABLES = ("security_findings", "tenants", "users", "incidents")


def has_migration_history() -> bool:
    """Whether this database has ever been migrated by this runner.

    A restored dump carries schema_migrations with 001-145 recorded, which is itself proof the base schema was in
    place when they were applied. Only a database with NO history needs the base-schema check, so this guard can
    never block a healthy restore."""
    return psql("SELECT to_regclass('public.schema_migrations') IS NOT NULL;", tuples_only=True).strip() == "t"


def missing_base_tables() -> list[str]:
    present = set()
    for table in BASE_SCHEMA_TABLES:
        out = psql("SELECT to_regclass('public." + table + "') IS NOT NULL;", tuples_only=True)
        if out.strip() == "t":
            present.add(table)
    return [t for t in BASE_SCHEMA_TABLES if t not in present]


def applied() -> dict[str, str]:
    psql("""CREATE TABLE IF NOT EXISTS schema_migrations (
              version text PRIMARY KEY, name text NOT NULL, checksum text,
              applied_at timestamptz NOT NULL DEFAULT now(),
              applied_by text NOT NULL DEFAULT current_user, duration_ms integer);""")
    out = psql("SELECT version||'|'||coalesce(checksum,'') FROM schema_migrations;", tuples_only=True)
    return dict(line.split("|", 1) for line in out.splitlines() if "|" in line)

def main() -> int:
    misfiled = find_misfiled(STRAY_DIR, MIGRATION_DIR)
    if misfiled:
        print("ERROR refusing to run: SQL in " + str(STRAY_DIR) + " that this runner will NOT apply: "
              + ", ".join(misfiled) + " - move it into " + str(MIGRATION_DIR))
        return 3
    files = sorted(MIGRATION_DIR.glob("*.sql"))
    clashes = duplicate_versions(files)
    if clashes:
        print("ERROR refusing to run: migrations sharing a version number (the later one would be skipped silently): "
              + "; ".join(f"{v}: {', '.join(n)}" for v, n in clashes.items()))
        return 4
    absent = [] if has_migration_history() else missing_base_tables()
    if absent:
        print("ERROR refusing to run: this database does not have the platform's base schema (missing: "
              + ", ".join(absent) + "). These migrations alter those tables; they do not create them, and the "
              "repository cannot build them from nothing. Restore the gds-db dump into " + DB
              + " first, then run this runner again to apply whatever is still pending.")
        return 5
    done = applied()
    if not files:
        print("no migration files found"); return 0
    pending = 0
    for f in files:
        version = f.name.split("_", 1)[0]
        checksum = hashlib.sha256(f.read_bytes()).hexdigest()
        if version in done:
            recorded = done[version]
            if recorded == "pre-tracking (retro-registered)":
                # Registered retroactively without a checksum. Adopt the file's real
                # hash once so future edits are detectable, then continue.
                psql(f"UPDATE schema_migrations SET checksum='{checksum}' WHERE version='{version}';")
                print(f"adopted checksum for {f.name}")
                continue
            if recorded and recorded != checksum:
                print(f"ERROR {f.name}: already applied with a different checksum "
                      f"(recorded {recorded[:12]}, file {checksum[:12]}). Refusing to reapply.")
                return 2
            continue
        print(f"applying {f.name} ...", end=" ", flush=True)
        started = time.time()
        psql(f.read_text())
        ms = int((time.time() - started) * 1000)
        psql("INSERT INTO schema_migrations (version, name, checksum, duration_ms) "
             f"VALUES ('{version}', '{f.stem}', '{checksum}', {ms}) ON CONFLICT (version) DO NOTHING;")
        print(f"ok ({ms}ms)")
        pending += 1
    print(f"{pending} migration(s) applied, {len(done)} already recorded")
    return 0

if __name__ == "__main__":
    sys.exit(main())
