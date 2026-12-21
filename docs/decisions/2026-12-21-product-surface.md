# Product surface — the VPS is the product (B22)

Decided by the owner, 21 December 2026: **"VPS is the full product."**

This reverses the working assumption in [[Build Sequence]] B22, which proposed the Base44 app as the
product surface and the VPS static file as a status page. The direction is now the other way: the
Hostinger host serves the product, and the Base44 app is not the thing customers open.

## What is actually on the host

Measured from the repo on 21 December 2026. Three candidates exist; only two are published by the
automated deploy.

| Surface | Size | Published to | By |
|---|---|---|---|
| `apps/web` — the Base44 app's frontend, 1,258 files, package name `base44-app` | 220,117 lines of JS/JSX | `/var/www/app-v2/` | `scripts/ops/deploy.sh` (vite build, `npm ci`, adapter tests, mount-point and bundle checks) |
| `web/gds_app.html` → `web/dist/gds_app.html` — hand-maintained single file | 94,917 B | `/var/www/gds_app.html` | `scripts/ops/deploy.sh` via `scripts/ops/build_client.py`, with a manifest and a served-bytes check |
| `web/app-v2/` — static SPA, 8 pages, 13 endpoint references | 1,191 lines | nothing automatic; its README said to rsync it over `/var/www/app-v2/` | a human following the README |

The third one is the problem this decision exposes: its README instructed `rsync -a --delete
web/app-v2/ root@<host>:/var/www/app-v2/`, which is the **same target** deploy.sh publishes the React
app to. Following it replaces a build that was verified against its own hashes with an artifact nothing
verifies. That instruction has been removed and the directory is now reference-only.

Separately, the host last served `/var/www/gds_app.html` at 28,392 B from 14 November while the repo's
artifact is 94,917 B, so the served file is stale against the versioned one. That is a deployment fact,
not a code fact, and it is recorded rather than fixed here because the host is not reachable.

## Why `apps/web` is the surface that fits the decision

It is already redirected at the VPS API through exactly one file,
`apps/web/src/api/base44Client.js`: `const API = '/api'`, httpOnly cookie credentials, no password or
session value in the browser, and **zero** files import `@base44/sdk` directly. Its header states the
measured contract — `entities.<Name>.list` 1,016 calls, `functions.invoke` 428 calls over 142 names,
`auth.me` 21 — and two rules that make it honest: an entity the platform does not serve returns an
empty list *and* records itself in `unavailableEntities()`, and a function the platform does not
implement throws rather than resolving with an invented object.

That is the whole point of the decision. A surface that renders "not available on this platform yet"
is truthful; the builder app's own backend used to invent results, and the adapter exists so the
browser cannot.

## The measured gap

The adapter maps 65 entities and 9 functions. The app asks for far more:

| | Asked for | Mapped | Unmapped |
|---|---|---|---|
| Entities | 464 | 65 | **402** |
| Functions | 137 | 9 | **130** |

So 402 entity surfaces render "not available" and 130 function surfaces throw. This is the real
content of "VPS is the full product": the architecture is in place and roughly one surface in seven has
data behind it.

The list is committed as `docs/product-surface/coverage-baseline.json` and pinned by
`tests/test_product_surface.py`, so the gap can only shrink deliberately. A page that starts calling a
new entity fails the guard until that entity is either mapped to a real route or added to the baseline
as a known absence.

## Still open

Which of the two published artifacts is the front door: `apps/web` at `/v2/`, or the single-file
`gds_app.html` at `/`. The decision above settles the *host*, not the *file*. B24 and B25 (every page
wired to a real endpoint; loading, empty and error states) can only be built once, so they need that
answer. The adapter work is the part consistent with this decision either way, which is why it comes
first.
