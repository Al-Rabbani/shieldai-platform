# AI Risk Resourcing Record

**Owner:** Sidique Jeleel · **Recorded:** 1 December 2026 · **Review:** 1 June 2027

## What is resourced

NIST AI RMF MANAGE-2.1 asks whether the resources to treat AI risk actually exist. For a one-person company the honest
answer is not a headcount table. It is this:

| Resource | Committed | Evidence it exists |
|---|---|---|
| Named accountable owner | Sidique Jeleel, recorded against all five AI systems with a dated assignment | `ai_models.accountable_owner`, `owner_assigned_at` |
| Time | The owner's own working time. No separate allocation is recorded, because there is nobody to allocate it to | governance review 1 Dec 2026 |
| Tooling | The platform's own registers and collectors: AI system registry, AI risk register with snapshots, evaluation record, nightly cycle | `scripts/ops/ai_risk_cycle.py`, cron 04:55 |
| Money | **No dedicated AI risk budget line.** Model API spend is not recorded per invocation, so it cannot be budgeted against | benefit and cost assessment, 1 Dec 2026 |
| External assurance | None commissioned. No independent review of the AI systems has been performed | — |

## What is explicitly not resourced

- **No second person** to review an AI risk decision. Every risk decision is made and reviewed by the same person.
- **No dedicated AI risk budget.** Spend is a variable cost inside general platform running costs.
- **No independent assurance.** Nothing outside this platform has examined the AI systems.

## Determination

Resourcing is sufficient for the scale at which the systems currently run (five call sites, 90 recorded invocations) and
insufficient for anything larger. The specific trigger that would change this: the first MSSP customer whose data
reaches these systems, or the first AI system that takes an action against a customer's estate. At that point a second
reviewer and an independent assessment stop being optional.

This record is a statement of what exists, not a plan to expand it.
