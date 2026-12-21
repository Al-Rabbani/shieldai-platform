# The frontend's 464 entities are not the platform's tables

**Date:** 21 December 2026
**Status:** decided, measured
**Affects:** B24 (every page wired to a real endpoint), B25, the whole of P5

## What was measured

`scripts/ops/project_entity_coverage.py`, against the repo, offline:

| | |
|---|---|
| Entities the frontend calls | 464 |
| Mapped by the adapter's explicit routes | 65 |
| Left to `GET /entities/<Name>` | 402 |
| …whose name matches a table a migration declares **with** `tenant_id` | **5** |
| …whose name matches a declared table **without** `tenant_id` | 1 |
| …whose name matches nothing a migration declares | **396** |
| Tables declared across the migrations | 76 |

The five: AccessReview, AccessReviewItem, CorrectiveAction, IncidentTimeline, RegulatoryNotification.
The one without `tenant_id`: ComplianceControl (`compliance_controls` is a global catalogue keyed on
`framework_key`, so the store route is right to refuse it).

## What it means

The store route built this week works, and it will serve five of the 402. The other 396 do not have a
table on this platform under any spelling of their name. They are Base44 entity schema names
(`ASMAsset`, `RTAsset`, `AIPolicy`, `PromptAttack`, `DarkWebAlert`…) and the data behind them lived in
Base44's own database, not in the VPS Postgres.

So B24 cannot be closed by mapping. Two honest outcomes exist per entity, and they are different work:

1. **The capability is real and should exist on the VPS.** Then it needs a table, a migration with
   `tenant_id` and RLS, a route, and a collector that fills it. That is a capability build, not a
   mapping, and the page has nothing to display until the collector has run at least once.
2. **The page is a rendering of a capability that does not exist.** Then it should be deleted rather
   than left showing an absence. A page that says "not available on this platform yet" on 396 surfaces
   is 396 pages of scaffolding, and it makes the product look larger than it is.

Leaving all 396 in place with a generic absence message is the one option that must not be taken: it
costs nothing to write and it tells every reader that the platform is 464 entities wide when six of
them are.

## What follows

- The adapter's fallback stays. It is correct and it will answer the five, plus anything a later
  migration declares.
- `docs/product-surface/coverage-baseline.json` keeps the 402 as a pinned absence so it cannot grow
  silently, and `entity-store-projection.json` records how much of it the store can reach.
- The next P5 work is a per-entity decision, not a mapping pass. The input to that decision is which
  of the 464 the product actually needs; that is the owner's call, not a measurement.

## Follow-up, same day: two thirds of the "402" were files nothing loaded

The 402 figure was measured over the whole tree. It was measured wrong, in the direction that
flattered the backlog: `scripts/ops/measure_page_reachability.py` walks the import graph from
`apps/web/src/main.jsx` and found **908 of 1,263 modules unreachable**, including **684 of 784 page
files**. There is no `import.meta.glob`, no `React.lazy` and no template-string dynamic import in the
tree, so the static graph is the whole graph.

The 908 were moved to `apps/web/quarantine/` with a manifest and a README (they are preserved, not
deleted; restoring one is a `git mv` plus an import in `App.jsx`). Measured after the move:

| | combined | shipped | quarantined |
|---|---|---|---|
| Entities called | 464 | **96** | 425 |
| No explicit route | 402 | **44** | 382 |
| …servable by the store route | 5 | **2** | 5 |

So B24 is a 44-entity backlog, not 402, and the shipped surface is 96 entities and 16 functions, not
464 and 137. Both figures are now pinned: `docs/product-surface/coverage-baseline.json` holds the
shipped one and `entity-store-projection.json` holds both scopes with the reason they differ.

Two guards: `tests/test_frontend_reachability.py` fails if any module under `src/` becomes
unreachable again, and if the quarantine manifest and the tree disagree. `test_product_surface.py`
recomputes the adapter's header, which now states the shipped figures.

Three tests were found asserting on files that ship nothing, and were repointed rather than deleted:
`attack-paths.test.mjs` guarded a second `pages/cloud/AttackPathsPage.jsx` (the router loads the
redteam one), and `test_answer_card.py` guarded `shared/PageFooter.jsx`, which only quarantined pages
imported, so the shipped app renders no footer at all.
