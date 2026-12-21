# GDS OS — Control Plane (app-v2)

Static-first SPA. No framework, no build step, no dependencies. Serve the
directory as-is; there is nothing to compile.

## NOT PUBLISHED — reference only

**Do not rsync this directory to the host.** The deploy instruction that used to live here targeted
`/var/www/app-v2/`, which is the same path `scripts/ops/deploy.sh` publishes the built React app
(`apps/web/dist`) to. Following it would replace an artifact whose bytes are verified against its own
build with one that nothing verifies, and it would do so with `--delete`.

This directory is kept as a reference implementation: it is the smallest honest reading of the same
API (8 pages, 13 endpoints, no mock data, no comforting zeros), and its rules are the ones B24 and B25
ask for. The declared product surface is recorded in
`docs/decisions/2026-12-21-product-surface.md`; whether the front door is this client, `apps/web` or
the single-file `gds_app.html` is still open.

## Layout

    index.html          shell: sidebar, topbar, login gate, view container
    assets/css/app.css  design tokens, dark/light themes, components
    assets/js/api.js    fetch client: cookies, timeout, error normalisation
    assets/js/ui.js     primitives: badges, tables, cards, skeletons, states
    assets/js/views.js  the 8 pages
    assets/js/app.js    hash router, nav, auth flow, theme persistence

## Rules this client holds itself to

- **No mock data.** Every value comes from a real API response.
- **No comforting zeros.** A failed request renders an error panel; it never
  renders `0`, because a broken dependency must not look like a clean result.
- **Honest empty states.** Where the backend genuinely has no records, the page
  says why (for example: no correlation rule has produced an incident yet).

## Authentication

Cookie-based, not bearer. `POST /auth/login` sets `gds_access_token` and
`gds_refresh_token`; requests must send cookies (`credentials: same-origin`).
Sending the token value as `Authorization: Bearer` returns 401.

## Routes

`#/overview` `#/findings` `#/incidents` `#/agents` `#/missions` `#/cloud`
`#/approvals` `#/audit`
