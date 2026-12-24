# Install bundle — status, provenance, and the one sequence to follow

**Figures measured against source commit `3f10b25`** (which was `origin/main` when this page was written).
**Artifact to install:** the one you were handed. Its identity (name, both checksums, file count) is in the
release record shipped with it, `docs/ops/handover-bundle-2026-12-23.md`, which lists every cut and marks the
newest as the one to install. This page deliberately does NOT name a specific archive: a file inside an archive
cannot name the archive it is in, and a page that hardcodes one goes stale the moment the bundle is re-cut
(the reason the manifest is a release record rather than a tree fact).

This page is the **single end-to-end instruction**. Begin at "Begin here" and stop at "Done means".
Everything above that line is what the bundle is; everything below is what it does not prove.

---

## Begin here

1. **Get the artifact and verify it before decrypting.** The manifest holds the encrypted SHA-256, the
   decrypted SHA-256 and the file count (2,495). Check the encrypted hash first: a corrupt download must fail
   before it becomes a tar file.
2. **Decrypt with the backup passphrase** and extract. The archive extracts under `gds-os-3f10b25/`; it does
   not spray files into the working directory.
3. **Read `install/INSTALL.md`** for the sequence, the hardcoded paths (`/opt/gds-os`, `/opt/.env`, `/opt/tools`,
   `/opt/gds-runner`) and the traps that have already caused production failures. Read `install/SERVICES.md`
   for the service definitions. Neither replaces this page; this page says in what order they apply.
4. **Do NOT encrypt the root volume.** This is decided, not open (owner, 24 Dec 2026: one VPS only).
   `docs/ops/boot-unlock-decision.md` records why. In short: the old host had a single-keyslot LUKS2 root with a
   dropbear initramfs, so every reboot parked it at a remote-unlock prompt with nothing listening, which is what
   kept it dark from 11 December. There is no vTPM on this plan, and Tang/Clevis needs a second always-on server.
   The consequence is stated plainly in `docs/security/cryptography-policy.md`: a copy of the database file taken
   from a powered-off or snapshotted disk is readable. The controls that make that acceptable are encrypted
   backups, `/opt/.env` at 600, tenant RLS and no plaintext credentials, and the register fails if one lapses.
5. **Run `install/preflight.sh`.** It is read-only (verified: no write or install primitive in it). It tells you
   what is missing before you install rather than after.
6. **Install, then restore the database, then migrate — in that order.** `scripts/ops/migrate.py` refuses with
   exit 5 and names the dump when a database has no migration history, because 86 of the 131 migrations ALTER
   tables that the hand-made base schema created. From an empty database 44 apply and 86 fail. The dump is not
   optional and migration is not a substitute for it.
7. **Apply the pending migrations.** A restore-shaped database has history through `m145`; the pending range is
   `m146`–`m156` (eleven files, twelve new tables, and `m156` alters `agent_tasks` rather than creating).
8. **Prove the running sha.** `GET /health/version` must return the commit you installed, not a hardcoded
   string. A deploy that cannot name what is running cannot be rolled back on evidence.
9. **Prove backups and point-in-time recovery before calling it production.** Two consecutive dated dumps, one
   of them off-host, one restore actually performed, and WAL archiving rehearsed. A backup that has never been
   restored is a hypothesis.

## Done means

- `/health/version` returns the installed sha and `/health/ready` returns 200.
- All 131 migrations are recorded in `schema_migrations`, and `migrate.py` reports nothing pending.
- `node --test apps/web/tests/` passes and the frontend build completes on the host (the gate `deploy.sh` runs).
- One dated dump exists off-host, and a restore of it has been performed and counted.
- The host boots unattended, or the unlock path is documented and monitored from off the host.

---

## What is in the bundle

| Item | Where | Note |
|---|---|---|
| Full platform source | the archive | 2,495 files at `3f10b25`. Not a subset: the offensive tooling (pentest modules, runner, crons, toolset image) is in it. |
| Environment contract | `install/.env.example` | Every variable referenced in code, with the code's own defaults; required ones marked. No secrets. |
| Install sequence and traps | `install/INSTALL.md` | Figures recomputed from the tree by `tests/test_install_guide.py`. |
| Service definitions | `scripts/ops/services_up.sh` | Authoritative. Defines **nats, neo4j, qdrant, seaweedfs, temporal** with the healthchecks each image can actually answer. |
| Migrations | `migrations/security_isolation/` | 131 files. Two numbering ranges, documented in `INSTALL.md`. |
| Preflight | `install/preflight.sh` | Read-only. |

## What is genuinely NOT in the bundle

Only four things, and none of them can be invented safely:

1. **`/opt/tools`** — the scanner binaries and `nuclei-templates`. `scripts/ops/install_scanners.sh` fetches
   them; `install/tools-residual.sh` closes the assets that script does not create.
2. **`/opt/gds-runner`** — the isolated tool runner with its own virtualenv.
3. **The Python virtualenv** — rebuild from `apps/api/requirements.txt`.
4. **Secrets** — `/opt/.env` is not in the source archive. The values are in the encrypted configuration
   archive, which is a separate artifact and stays sealed.

## What this bundle does not prove

- **The install has never been run end to end on a clean host from this tree.** Everything above is measured
  from the repository; nothing here is a rehearsal of the install itself.
- **The migration chain cannot build its own database.** From empty, 44 of 131 apply. The dump is the path.
- **The 19 December export is a proven PostgreSQL recovery, not a proven full-stack recovery.** `gds_os`,
  `temporal` and `temporal_visibility` were each restored and counted exactly. Neo4j, Qdrant and the object
  store were archived and never restored, so they are unverified.
- **Redis has no recoverable definition.** It ran in production and appears in neither `scripts/ops/` nor
  `deploy/`. `install/services-redis.addendum.sh` reconstructs it and says so.
- **No route has ever run against a live database from this tree.** The suite proves behaviour, not wiring.

## History of this page, because a status page that quietly rewrites itself is not evidence

The first version of this page named `bd11e3e`, claimed 120 migrations, and listed as blocker 1 that there were
"no container definitions anywhere in the repo for Temporal, Qdrant, MinIO, NATS and Neo4j". That blocker was
false when it was written and contradicted the correction appended to the same file: `scripts/ops/services_up.sh`
has defined all of them since the 28 November rebuild, and MinIO was withdrawn upstream in favour of SeaweedFS.
A page whose header tells the installer to invent containers its footer says already exist costs a day and
teaches him to distrust the rest. The page is now regenerated against a measured tree and
`tests/test_install_status.py` recomputes its figures, so it cannot drift back.
