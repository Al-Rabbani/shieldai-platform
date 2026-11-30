# Production environment template

`/opt/.env` is host state: it is NOT in the repository and a rebuild does not restore it. This file records every
key a rebuilt host must carry, and the values that are security-relevant rather than secret. Secret VALUES are
never written here - only names and the required setting.

## How to restore a rebuilt host

1. Create `/opt/.env` owned by root with mode 600. Never 644, never in a repository.
2. Fill the secrets from the password vault (database password, JWT secret, AWS keys, Stripe keys, Backblaze keys,
   GitHub token, Hostinger token).
3. Set the security-relevant values below exactly. Each one has caused a real defect when wrong.

| Key | Required value | Why it matters |
|---|---|---|
| `COOKIE_SECURE` | `true` | False issued session cookies without the Secure flag on an HTTPS-only platform (fixed 30 Nov 2026) |
| `GDS_DB_POOL_ENABLED` | `1` (API program only) | NullPool cost 29ms per query; the API program sets it in `config/supervisor/gds-os.conf` |
| `GDS_DB_POOL_SIZE` / `GDS_DB_MAX_OVERFLOW` | `3` / `3` | Sized to the worker count; oversized pools exhaust `max_connections` |
| `PROMETHEUS_MULTIPROC_DIR` | `/var/run/prometheus-multiproc` | Without it multi-worker counters are per-process and lie; the dir must exist before import |
| `GDS_TENANT_ID` | the platform tenant UUID | Scripts that omit it fail on NOT NULL; there are no tenant_id defaults |
| `GDS_ALLOW_PUBLIC_SIGNUP` | `false` | Public sign-up granted platform_owner to anyone who found the page |
| `JWT_SECRET_KEY` | >= 32 bytes, CSPRNG | Session assertions are signed with it |
| `DATABASE_URL` | role `gds`, not a superuser | A superuser role silently bypasses row-level security |

## Checked by

`scripts/ops/assess_compliance.py` fails the key-management control when `/opt/.env` is not mode 600, when the JWT
secret is shorter than 32 bytes, or when a `.env` file is tracked in git. This document is the rebuild checklist; the
collector is the enforcement.
