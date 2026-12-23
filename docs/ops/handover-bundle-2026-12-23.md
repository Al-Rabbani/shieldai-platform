# Handover bundle — 23 December 2026

The source artifact for the reinstall, cut from a commit rather than from a working tree, encrypted with the
backup passphrase already held in the vault, and verified by running both suites **from the extracted archive**.

## The four artifacts

| # | Artifact | Contents | State |
|---|---|---|---|
| 1 | **`gds-os-source-603926b.tar.gz.gpg`** (new, this note) | The platform source at commit `603926b` | **New.** Cut 23 Dec 2026. |
| 2 | `gds-db.tar.gz` | `db_gds_os` + `temporal` + `temporal_visibility` + globals | **19 Dec 2026, still current.** The stack has been down since 11 Dec and PostgreSQL reported a clean shutdown, so no data has been written since the dump. |
| 3 | `gds-code-config.tar.gz` | `/opt/.env` (the real secret values), nginx, letsencrypt, supervisor, ssh host keys, root crontab, the 14 `gds-*` ops scripts, LUKS header image | **19 Dec 2026, still current.** Nothing in it has changed since. |
| 4 | `gds-persistent-data.tar.gz`, `var-state` | neo4j, qdrant, minio, /var state | **19 Dec 2026, still current.** |

Artifacts 2–4 were uploaded to private storage on 19 Dec under the runbook
`36a60543315713dd6d250ad81b63b7cc_GDS_VPS_EXPORT_RUNBOOK.md`. Artifact 1 is new and is uploaded alongside them.

## Artifact 1 — the numbers

| | |
|---|---|
| Vault file | `mp/private/6a14246111a4fa5e22999619/f0eed5f314434c3913f82ce25bf3ac1f_gds-os-source-603926btargz.gpg` |
| Cut from | commit `603926b` (`git archive HEAD`) |
| Encrypted size | 5,081,072 bytes |
| Encrypted SHA-256 | `8046f9c06e62bc1505ac53738d8289d9c6c0aeb1216d10960c19ab0341077b53` |
| Decrypted size | 5,080,971 bytes |
| Decrypted SHA-256 | `1a3a5b1621a428882b80039e8dcd111af31303760d4d15627ccd18cbba05b875` |
| Files | 2,487 |
| Cipher | GPG symmetric, AES-256, keyed with the backup passphrase |

## What was verified, and how

1. **It decrypts with the backup passphrase and the bytes are identical.** The encrypted file was decrypted and
   the plaintext SHA-256 compared to the source archive: identical. A hash of an artifact nobody can open proves
   nothing.
2. **Both suites run from the extracted archive, not from the repository.** Extracted to a clean directory:
   `node --test apps/web/tests/` → **194 passed, 0 failed**; `pytest tests -q` → **2,383 passed, 39 skipped,
   0 failed**. This is the completeness proof: a file the suites need that was never committed would be absent
   from the archive and the run would fail.
3. **The paths the install depends on are present**: `migrations/security_isolation/m146`–`m155`,
   `apps/api/gds_api/governance_reports_api.py`, `apps/web/src/api/base44Client.js`, `scripts/ops/deploy.sh`,
   `scripts/ops/migrate.py`, `install/INSTALL.md`, `install/.env.example`.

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
guide. It was caught by reading the guide back out of the archive. Always read the artifact back before calling
it delivered.
