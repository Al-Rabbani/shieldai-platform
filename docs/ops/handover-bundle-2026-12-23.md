# Handover bundle — 23 December 2026

The source artifact for the reinstall, cut from a commit rather than from a working tree, encrypted with the
backup passphrase already held in the vault, and verified by running both suites **from the extracted archive**.

## The four artifacts

| # | Artifact | Contents | State |
|---|---|---|---|
| 1 | **`gds-os-source-f0cdf02.tar.gz.gpg`** (new, this note) | The platform source at commit `f0cdf02` | **New.** Cut 23 Dec 2026, superseding the `5218f1e` cut of the same day. |
| 2 | `gds-db.tar.gz` | `db_gds_os` + `temporal` + `temporal_visibility` + globals | **19 Dec 2026, still current.** The stack has been down since 11 Dec and PostgreSQL reported a clean shutdown, so no data has been written since the dump. |
| 3 | `gds-code-config.tar.gz` | `/opt/.env` (the real secret values), nginx, letsencrypt, supervisor, ssh host keys, root crontab, the 14 `gds-*` ops scripts, LUKS header image | **19 Dec 2026, still current.** Nothing in it has changed since. |
| 4 | `gds-persistent-data.tar.gz`, `var-state` | neo4j, qdrant, minio, /var state | **19 Dec 2026, still current.** |

Artifacts 2–4 were uploaded to private storage on 19 Dec under the runbook
`36a60543315713dd6d250ad81b63b7cc_GDS_VPS_EXPORT_RUNBOOK.md`. Artifact 1 is new and is uploaded alongside them.

## Artifact 1 — the numbers

| | |
|---|---|
| Vault file | `mp/private/6a14246111a4fa5e22999619/0bcc3d4da31455aab85c9d2d50931751_gds-os-source-f0cdf02targz.gpg` |
| Cut from | commit `f0cdf02` (`git archive --prefix=gds-os-f0cdf02/ HEAD`) |
| Encrypted size | 4,971,832 bytes |
| Encrypted SHA-256 | `2712e723147e143ea03dd1603c84399bad868ecbac7e77ef21edf214858cb160` |
| Decrypted size | 4,971,731 bytes |
| Decrypted SHA-256 | `332c3f295b14f92263c80458ee0397d917d1f9a1b3cb91c1995669e6fc560daf` |
| Files | 2,493 |
| Extracts to | `gds-os-f0cdf02/` (this cut carries a prefix; `5218f1e` did not, so it sprayed 2,488 files into the working directory) |
| Cipher | GPG symmetric, AES-256, keyed with the backup passphrase |

### What changed from `5218f1e` to `f0cdf02` — four commits, all measured

| Commit | Defect closed |
|---|---|
| `7624b78` | The encryption register measured a device it had guessed (`/dev/sda2` hardcoded) instead of discovering it; the runbook row said the disk was not encrypted. |
| `ccf97b5` | The install guide told the installer to expect a `minio` container that cannot be pulled from any registry, and that neo4j was systemd-managed. `services_up.sh` starts five containers including neo4j and seaweedfs. |
| `25df34b` | `gds-docker-fw.sh` had never been run by anything, and omitted 8000 (the API) and 7474/7687 (Neo4j). It now has a unit, a deploy step that fails if it will not start, and it verifies each rule instead of discarding every error. |
| `f0cdf02` | `.coverage.json` was tracked, 1.5 MB of it, and the host's weekly cron rewrites the same path. Untracked and gitignored: that is most of the 111 KB this cut is smaller. |

## What was verified, and how

1. **It decrypts with the backup passphrase and the bytes are identical.** The encrypted file was decrypted and
   the plaintext SHA-256 compared to the source archive: identical. A hash of an artifact nobody can open proves
   nothing.
2. **Both suites run from the extracted archive, not from the repository.** The delivered `.gpg` was decrypted
   and extracted to a clean directory, and the suites run there: `node --test apps/web/tests/` →
   **194 passed, 0 failed**; `pytest tests -q` → **2,411 passed, 40 skipped, 0 failed**. This is the
   completeness proof: a file the suites need that was never committed would be absent and the run would fail.
   The 40th skip is `test_the_named_source_commit_is_a_real_ancestor_of_head`: `git archive` carries no `.git`,
   so the commit cannot be resolved in the archive. That test failed the first time this was run from a bundle
   (1 failed / 2,391 passed) and now skips with that reason instead. A guard that cannot hold in the place the
   artifact is actually used must say so.
3. **The paths the install depends on are present**: `migrations/security_isolation/m146`–`m155`,
   `apps/api/gds_api/governance_reports_api.py`, `apps/web/src/api/base44Client.js`, `scripts/ops/deploy.sh`,
   `scripts/ops/migrate.py`, `install/INSTALL.md`, `install/.env.example`.

## Two facts about this artifact that a hash does not tell you

- **The hash identifies this file, not the commit.** `git archive` gzips with the current time, so re-cutting
  the same commit produces different bytes. Content identity was checked by extracting and comparing the file
  list, not by re-hashing: 2,488 files.
- **`apps/web/dist/` is not in it, and should not be.** It is gitignored build output, produced by
  `npm run build` during deploy. The tree the suites ran in had `dist/gds_app.html` and `dist/manifest.json`
  present because they were generated there, which is why a whole-tree hash of the used tree does not match the
  archive. Nothing the install needs is missing.

## Laydown order, and the one trap

1. Base OS, packages, `/opt/gds-os` (INSTALL.md steps 1–2).
2. **Artifact 3** — `/opt/.env` and the host configuration, so the database credentials exist before anything
   reads them.
3. **Artifact 2** — the database restore. This is the only source of the base schema: migrations create 76 of
   the 145 tables and 69 exist nowhere in the repository.
4. **Artifact 1** — lay the source over the tree. **Artifact 3 contains the repository at `bd11e3e`**, which
   predates every fix from 22–23 December: the Day 1 routes, the `migrate.py` fixes, the install guide's
   corrected figures. If artifact 1 is not laid down over it, the host runs the older tree and the ten pending
   migrations are not there to apply.
5. `python3.11 scripts/ops/migrate.py` — skips the 120 files recorded in the restored `schema_migrations` and
   applies `m146`–`m155`. **Restore before migrate**: 86 of the 130 files alter tables the restore provides.
6. Virtualenv, containers, API, then `/health/version` for the deployed SHA.

## Still not proven

- **Nothing in this bundle has been executed on a host.** Both suites are offline. The install guide has never
  been run end to end on a clean machine.
- **The database artifact is six days old.** Nothing wrote to it since 11 Dec, but that is an inference from the
  clean-shutdown record, not a measurement of the dump.
- **Only `gds_os` is a proven restore.** `temporal`, `temporal_visibility`, neo4j, qdrant and minio were archived
  but never restored.
- **The encrypted artifact is not signed**, only symmetrically encrypted, so possession of the passphrase is the
  whole of the trust.

## The rule this note exists to enforce

**An archive is cut from a commit, so nothing uncommitted ships.** The first cut in this session was made while
the install guide's corrections and their guard test were still uncommitted, so the archive contained the stale
guide. It was caught by reading the guide back out of the archive. A second cut was superseded within minutes by
the fix that made the git-dependent guard skip in an archive, so this artifact is the third. Always read the
artifact back before calling it delivered, and re-read it after the last commit rather than before.
