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

## Follow-up: the cheap fix is an alias, and it does not hold

The 44 shipped entities with no route have a tempting one-commit answer: point each name at a table
that already exists under a similar name. `ContainmentAction` → `incident_containment_actions`,
`BoardReport` → `custom_reports`, `DataCatalog` → `data_inventory`, `SlackAlertSetting` →
`webhook_endpoints`. Fifteen such pairs looked plausible enough to test.

`scripts/ops/project_entity_aliases.py` scores each pair on two gates: does the table answer the fields
the page actually reads, and is it the same object. The field lists come from the app's entity schema,
or, where that was not available, from the page that reads it — a guessed contract would have measured
my assumptions instead of the product.

| entity | table | fields answered | verdict |
|---|---|---|---|
| PostureAlertConfig | drift_alert_configs | **100%** (1 of 1) | **different question** |
| ContainmentAction | incident_containment_actions | 33% (5 of 15) | too few columns |
| ComplianceEvidenceAudit | compliance_assessment_history | 33% (1 of 3) | too few columns |
| SlackAlertSetting | webhook_endpoints | 20% (1 of 5) | too few columns |
| LicenseRisk, NationalThreat | component_lifecycle, threat_intel_advisories | 10% | too few columns |
| Organization, MSSPClientOrganization | org_settings, mssp_onboarding_records | 7–8% | too few columns |
| DataCatalog, EvidenceLibrary, BoardReport, CopilotReport, OrganizationRiskProfile, SBOM, SelfHealingEvent | data_inventory, finding_evidence, custom_reports ×2, risk_register, component_lifecycle, remediation_plans | 0% | too few columns |

**0 of 15.** The most useful row is the first. `PostureAlertConfig` answers 100% of what its page reads,
because the page reads exactly one boolean, `is_enabled` — and it still must be refused: the page asks
whether an alert fires when the **posture score drops**, while `drift_alert_configs` configures
**configuration drift** alerts. Reading that column would put a confident "enabled" in front of a
different question, which is the same failure as a dashboard printing a zero it did not measure.

Two of the rejections are worth naming because the words are identical and the objects are not:
`custom_reports` is a **saved query** (columns, filters, row limit) and `BoardReport` is a **generated
document** (period, measured figures, content). `data_inventory` inventories database tables;
`DataCatalog` is a catalogue of datasets with owners.

`tests/test_entity_aliases.py` (8) pins the result: no candidate is an alias today, every candidate
states where its contract came from, every rejection carries a reason, the column gate refuses
ContainmentAction, the full-coverage case is refused on meaning, and the no-table branch is exercised
directly. Adding an alias later is allowed, but it has to change that test with evidence.

So the 44 stay a build-or-delete backlog. The next build is the first of the "generated from measured
data" family, where no collector is needed because the figures already exist.
