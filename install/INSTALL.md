# GDS OS — Installation Guide (figures measured against source commit `0de26a8`)

**Read the status section first.** This guide is derived from the actual repository and from
measured production experience. It has NOT been executed end to end on a clean host.

## Hard requirements the code imposes

- **Install path is `/opt/gds-os`. Not a convention, a requirement.** `scripts/ops/migrate.py`
  hardcodes `/opt/gds-os/migrations/security_isolation`, and `scripts/ops/deploy.sh` references
  `/opt/gds-os`, `/opt/.env`, `/opt/tools`, `/opt/gds-runner`. Installing elsewhere requires
  editing those files.
- **Environment file is `/opt/.env`.** `apps/api/start_gds.sh` sources it with `set -a` before
  starting uvicorn. Permissions must be `600`.
- **Python 3.11** (the virtualenv in production is `python3.11`).
- **PostgreSQL 15.** The migrations and RLS policies assume 15.x.
- **`apps/api/requirements.txt` has 193 pins.** `deploy.sh` does NOT run `pip install`, so a fresh
  host needs an explicit install from that file.

## Install sequence

1. **Base OS.** Ubuntu 22.04 or 24.04, then:
   `postgresql-15`, `python3.11` + `venv`, `nginx`, `supervisor`, `redis-server`, `docker.io`,
   `prometheus-node-exporter`, `git`, `zip`, `unzip`.
2. **Place the source** at `/opt/gds-os` (owner root, group root).
3. **Create the environment file.**
   `cp install/.env.example /opt/.env && chmod 600 /opt/.env`, then fill every blank.
   All 16 `[REQUIRED]` entries must be set or the API will not start. Generate fresh values for
   `JWT_SECRET_KEY` and the database passwords. Do not reuse production secrets.
4. **Create the database and role.**
   Create the database, a login role, and a non-superuser runtime role. The application expects
   a runtime role that is subject to row-level security.
5. **Build the virtualenv.**
   `cd /opt/gds-os/apps/api && python3.11 -m venv venv && ./venv/bin/pip install -r requirements.txt`
   Then verify a tool that is not part of the API process still runs, because endpoint smoke tests
   cannot detect a broken scanner: `./venv/bin/semgrep --version` must exit 0.
6. **Apply migrations — AFTER the database restore, never before.**
   `python3.11 scripts/ops/migrate.py` — 131 files under `migrations/security_isolation/`, recorded
   in `schema_migrations` with a checksum. It refuses to reapply a file whose checksum changed.
   Migrations must be idempotent.

   **The order is restore, then migrate.** 86 of the 131 files ALTER tables the base schema
   created by hand before this runner existed; they do not create them. Measured 23 Dec 2026 on
   PostgreSQL 15.20: from an empty database 44 of 131 apply and the rest fail on the first
   `relation ... does not exist`. On the restored dump the runner skips the 120 files already
   recorded and applies the eleven pending ones (`m146`–`m156`). If it is run against a database with
   no migration history and no base schema it now stops with **exit 5** and a sentence naming the
   dump, rather than dying inside `001` with an error that points at the wrong file.

   **ORDERING IS ALPHABETICAL, NOT NUMERIC.** `migrate.py` does `sorted(glob("*.sql"))`. The set is
   currently consistent by accident: 69 files are zero-padded `001_` to `069_`, and 62 are
   `m094_` to `m156_`. Digits sort before letters and every `m` name is the same width, so the
   alphabetical order happens to equal the intended numeric order. **Do not add a file named
   `m046_...` — it would sort after `069` and run out of order.** If you add a migration, use the
   next number in the existing `m` convention, or rename the whole set deliberately.
   Two gaps exist in the numbering and should be confirmed as intentional: **070-093 are absent**,
   and **m128 is absent**.
7. **Seed the first tenant, role and admin user**, then confirm login works before proceeding.
8. **Install host configuration** from the repository copies, not hand-edited files:
   `config/cron/root.crontab` (the authoritative crontab), `deploy/logrotate/gds-os`,
   `deploy/postgres/10-gds-archive.conf`, `deploy/systemd/postgresql-docker-order.conf`,
   `deploy/tmpfiles/gds-prometheus.conf`, `config/prometheus/*`, and the supervisor unit that
   runs `apps/api/start_gds.sh`.
9. **Start and verify.** API binds `127.0.0.1:8000` with one worker behind nginx. Check `/health`,
   then `/health/version` for the deployed SHA.

## Blockers — corrected 21 December 2026

The three blockers originally listed here have all been closed since this guide was first written.
They are recorded below with what closes them, because an installer that is told a gap exists when
it does not will either stop for nothing or waste hours rebuilding what already ships.

1. **Container and service definitions — CLOSED.**
   There is still no compose file in the tree, and that is deliberate: the definitions were
   recovered from the running host rather than invented. Use `scripts/ops/services_up.sh`
   (authoritative, rebuilt from `docker inspect`) plus `install/services-redis.addendum.sh` for
   Redis, which the recovered set omitted. Read `install/SERVICES.md` first.

   **`services_up.sh` defines exactly five containers: `nats`, `neo4j`, `qdrant`, `seaweedfs`,
   `temporal`.** This line used to say "temporal, qdrant, minio, nats. Neo4j is systemd-managed on
   this host", which was wrong in two ways that cost an installer time (corrected 23 Dec 2026):

   - **Neo4j is a container here, not systemd-managed.** `services_up.sh` runs
     `gds/neo4j-patched:local` with a `cypher-shell` healthcheck. An installer who believes it is
     systemd-managed never checks that container, and its healthcheck is the thing the
     `container_health` collector reads.
   - **The object store is SeaweedFS, not MinIO.** The MinIO community edition was withdrawn
     upstream in 2026 (Docker Hub and quay images deleted, `dl.min.io` returning 410), so any plan
     that starts a MinIO container is dead on arrival. SeaweedFS speaks the same S3 API on port
     9000, so the client code is unchanged. `scripts/ops/docker_services.sh` is the older
     definition and still names minio; `services_up.sh` supersedes it. An installer who expects
     `minio` will look for a container that never appears and conclude the object store failed.

2. **`/opt/tools` — CLOSED.**
   `scripts/ops/install_scanners.sh` installs the scanner fleet; `install/tools-residual.sh`
   installs what it misses (nuclei templates, wordlists, compact scripts). Verify with
   `command -v`, not by checking that a directory exists.

3. **`/opt/gds-runner` — CLOSED.**
   `scripts/ops/deploy.sh` installs the isolated tool runner during its deploy stage. It is not a
   separate manual step.

### The gap that IS real, and is not closable from this repository

**The base database schema does not exist in the source tree.** `migrations/security_isolation/`
creates 76 tables. The platform has 145. The remaining 69 — including `findings`, which nearly
every read path depends on — have **no `CREATE TABLE` anywhere in the repository**. They exist
only in the restored database.

The practical consequence: **a migration run alone cannot produce a working schema.** The
`db_gds_os.dump` restore is not a convenience or a data refresh, it is the only source of the base
schema. An install that skips it produces a database that starts clean and then fails on the first
query against `findings`.

The runner now enforces this ordering itself: a database with no migration history and no base schema is
refused with exit 5 instead of half-migrated.

This also settles the archive question. `install/.env.example` carries every variable name with the
secrets blanked, and `globals.sql` restores roles **with their existing passwords**. So `/opt/.env`
must carry the matching values from the config archive. Generating fresh database passwords on a
restored cluster leaves the roles unable to authenticate.

## Traps that have already cost production time

- **`PROMETHEUS_MULTIPROC_DIR` lives on tmpfs** and is empty after every boot. Without it the API
  dies on its first metric with `FileNotFoundError` and crash-loops while nginx serves 502 and every
  container still looks healthy. `start_gds.sh` now creates it; do not remove that.
- **`deploy.sh` checks out the local branch `main`, not `origin/main`.** Assert
  `local main == origin/main == the SHA you intend to ship` before deploying.
- **`deploy.sh` overwrites any `/etc` file it installs from the repository.** Edit the repo copy,
  never the host file.
- **104 of 145 tables enforce FORCE ROW LEVEL SECURITY.** The application must bind a tenant
  (`set_config('gds.tenant_id', ...)`) before querying or it returns zero rows **silently**.
- **PostgreSQL can lose its docker-bridge bind** if it starts before `docker0` exists at boot.
  The repo ships `deploy/systemd/postgresql-docker-order.conf` to order them; install it.
- **Never upgrade `opentelemetry-api` alone.** It breaks semgrep, silently disabling code scanning
  while every endpoint still returns 200.

## Verification status — read this honestly

| Item | Status |
|---|---|
| Env template covers every variable referenced in code | **Verified after correction.** First pass covered 102 of 106; a 21 Dec re-extraction found 12 missed names, now added (114 total). |
| Migration set present and ordered | **Verified** — 131 files present: 120 recorded on the host, `m146`–`m156` pending. Applying the eleven adds 12 tables (m156 alters `agent_tasks` rather than creating), so the split below becomes 88 created / 57 dump-only. |
| Requirements manifest complete | **Verified present** — 193 pins |
| Install guide executed on a clean host | **NOT verified** — never run end to end |
| Container/service definitions | **Recovered from the running host** — `scripts/ops/services_up.sh` + `install/services-redis.addendum.sh`. Not invented, not a compose file. |
| Base database schema | **Not in the repository.** Migrations create 76 of 145 tables; the other 69 exist only in `db_gds_os.dump`. The restore is mandatory. |
| `/opt/tools` and `/opt/gds-runner` | **Covered** by `install_scanners.sh`, `tools-residual.sh` and `deploy.sh`'s runner stage |
| Autonomy layer A1-A4 | **Logic verified** (118 acceptance tests, no database or model). **Not wired** into `execute_mission` and **not** run against a real stack. |
| Application starts on a fresh host | **NOT verified** |
| `.agents/skills/sync_builder_to_agent.py` | **Parses.** It shipped with an `IndentationError` (an unindented call inside a `try:`) until 23 Dec 2026. It is agent tooling, not the GDSA API, and is not on the install path. |

Treat this as a well-grounded starting point, not a proven installer.
