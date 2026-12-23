# The migration chain is not self-sufficient, and the runner could not apply its own directory

**Measured 23 December 2026** against PostgreSQL 15.20 (the version production runs), on a scratch cluster, by
applying `migrations/security_isolation/*.sql` in version order exactly as `scripts/ops/migrate.py` does.

## What was measured

| Run | Database | Result |
|---|---|---|
| Chain from empty | new cluster, no base schema | **44 of 130 applied, 86 failed** |
| First failure | `001_expand_backfill.sql` | `relation "security_findings" does not exist` |
| Pending files only | stub with `tenants`, `users`, `incidents`, `security_findings`, history recorded to m145 | **10 of 10 applied** |
| Empty database, runner | new cluster | refuses, exit 5, names the restore |

The 86 failures are all the same shape: a migration **alters** a table that the base schema created by hand before
this runner existed. `tenants`, `security_findings`, `incidents`, `users`, `roles`, `billing_events`,
`cloud_assets`, `ai_models`, `compliance_assessments`, `evidence`, `siem_correlation_rules` and the rest are not
created by any file in this directory. The repository therefore **cannot build the database it runs on**.

That is a real disaster-recovery gap, but it is **not** the reinstall path. The reinstall restores the `gds-db`
dump, which carries the base schema *and* `schema_migrations` with 001–m145 recorded. On that shape the runner
skips 120 files and applies the ten pending ones cleanly, which is the step the deploy depends on.

## Two defects fixed

**1. The runner could not apply two files in its own directory.** `psql(sql)` used `-c`, which refuses psql
meta-commands, and `001_expand_backfill.sql` and `002_enforce_rls.sql` both begin with `\set ON_ERROR_STOP on`.
Applying either through the runner died with `syntax error at or near "\"` — a message that points at the SQL
rather than at the runner. Latent only because both are already recorded on the host, so a *new* migration written
in the same style would have failed the deploy. The runner now feeds the script on stdin (`-f -`), which is what
psql expects a migration to be.

**2. A database without the base schema died at 001 with a misleading error.** The runner now checks the base
schema **only when the database has no migration history at all**, so the guard can never block a healthy restore,
and refuses with exit 5 and a sentence naming the dump. Proved both ways on the scratch cluster: empty database →
`ERROR refusing to run: this database does not have the platform's base schema (missing: security_findings,
tenants, users, incidents) ... Restore the gds-db dump into ... first`; restore-shaped database → applies the ten
pending files.

## What the four new routes need, and got

The Day 1 routes select columns from `board_reports` (m146), `compliance_gaps` (m147) and
`incident_containment_actions` (m107). Each query was run as written against a database where those migrations had
applied: all four resolve, no column is missing. `m107` was applied on the stub for that check because a restore
already has it recorded.

## Still unproven

- **No run against the real 145-table dump.** The stub reproduces the shape, not the contents; a table or column
  that differs between the dump and the migrations would not show up here.
- **RLS was not exercised.** The scratch cluster was queried as superuser, which bypasses row-level security. The
  tenant predicates in the routes are asserted in tests, not proved against a policy.
- **`db_postgres.dump`** (the maintenance database) is in the archive and has never been restored.
