# Handover bundle — 23 December 2026

The source artifact for the reinstall, cut from a commit rather than from a working tree, encrypted with the
backup passphrase already held in the vault, and verified by running both suites **from the extracted archive**.

## The four artifacts

| # | Artifact | Contents | State |
|---|---|---|---|
| 1 | **`gds-os-source-5218f1e.tar.gz.gpg`** (new, this note) | The platform source at commit `5218f1e` | **New.** Cut 23 Dec 2026. |
| 2 | `gds-db.tar.gz` | `db_gds_os` + `temporal` + `temporal_visibility` + globals | **19 Dec 2026, still current.** The stack has been down since 11 Dec and PostgreSQL reported a clean shutdown, so no data has been written since the dump. |
| 3 | `gds-code-config.tar.gz` | `/opt/.env` (the real secret values), nginx, letsencrypt, supervisor, ssh host keys, root crontab, the 14 `gds-*` ops scripts, LUKS header image | **19 Dec 2026, still current.** Nothing in it has changed since. |
| 4 | `gds-persistent-data.tar.gz`, `var-state` | neo4j, qdrant, minio, /var state | **19 Dec 2026, still current.** |

Artifacts 2–4 were uploaded to private storage on 19 Dec under the runbook
`36a60543315713dd6d250ad81b63b7cc_GDS_VPS_EXPORT_RUNBOOK.md`. Artifact 1 is new and is uploaded alongside them.

## Artifact 1 — the numbers

| | |
|---|---|
| Vault file | `mp/private/6a14246111a4fa5e22999619/ac85fcbdccedcf837eb1aed759292d32_gds-os-source-5218f1etargz.gpg` |
| Cut from | commit `5218f1e` (`git archive HEAD`) |
| Encrypted size | 5,083,450 bytes |
| Encrypted SHA-256 | `941e1c4581edeb9c86c4487b934ca0434128f8988c4466fdaa2d90ae88e4eb1f` |
| Decrypted size | 5,083,349 bytes |
| Decrypted SHA-256 | `1d98064cd117ed9b120af88f26385200ce73659d7a0d806e4fb89b797338a182` |
| Files | 2,488 |
| Cipher | GPG symmetric, AES-256, keyed with the backup passphrase |

## What was verified, and how

1. **It decrypts with the backup passphrase and the bytes are identical.** The encrypted file was decrypted and
   the plaintext SHA-256 compared to the source archive: identical. A hash of an artifact nobody can open proves
   nothing.
2. **Both suites run from the extracted archive, not from the repository.** The delivered `.gpg` was decrypted
   and extracted to a clean directory, and the suites run there: `node --test apps/web/tests/` →
   **194 passed, 0 failed**; `pytest tests -q` → **2,391 passed, 40 skipped, 0 failed**. This is the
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
