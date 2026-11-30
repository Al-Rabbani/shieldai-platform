# NIS2 incident reporting procedure

Version: 1.0
Owner: Sidique Jeleel (management body)
Effective: 2026-11-30
Regulation: NIS2 Directive (EU) 2022/2555, Article 23
Related: nis2 Art.23.1, 23.2, 23.3, 23.4, 23.5

## What this procedure is for

Article 23 sets statutory clocks that start the moment a significant incident is identified. They are short, they
run whether or not anyone is at a desk, and missing them is an offence in itself, separate from the incident. This
document is the procedure; the platform computes and tracks the clocks so they cannot be forgotten.

## The three clocks

| Stage | Deadline from detection | Content |
|---|---|---|
| Early warning | 24 hours | Whether the incident is suspected to be caused by unlawful or malicious acts, and whether it could have a cross-border impact |
| Incident notification | 72 hours | Initial assessment: severity, impact, indicators of compromise; an early warning is updated if the assessment changed |
| Final report | 1 month | Detailed description, type of threat, applied and ongoing mitigation, cross-border impact |

Where an incident is still ongoing at one month, an intermediate report is due at that point and the final report
follows within one month of the incident being handled.

## Who does what

- **Detection to assessment:** the platform opens an incident row and records an assessment in
  `regulatory_notifications` for every critical and high incident, with `status` of `reportable` or
  `not_reportable` and the reason. An incident is never left unassessed.
- **Decision to notify:** the owner (management body) decides. The platform records the decision; it does not
  notify an authority on its own.
- **Notification:** the owner submits to the competent CSIRT or supervisory authority for the sector. The
  submission timestamp is recorded in `early_warning_sent_at`, `notification_sent_at`, `final_report_sent_at`.
- **Evidence:** preserved under the platform's chain-of-custody records; nothing about the incident is deleted while
  a clock is running.

## What counts as significant

Any incident that has caused or is capable of causing severe operational disruption of the service or financial
loss, or that has affected or is capable of affecting other natural or legal persons by causing considerable
material or non-material damage. When in doubt, assess it: an assessment recorded as `not_reportable` with a reason
is defensible, an incident with no assessment is not.

## Rehearsal

The clocks are exercised against a tabletop exercise, not only described. `scripts/ops/rehearse_regulatory_reporting.py`
computes the three deadlines from an exercise incident, records rehearsal submission times, and fails if any
submission falls outside its deadline. A rehearsal proves the mechanism and the arithmetic; it is NOT evidence that
a real notification was ever made, and the register says so.

## Limitations, stated plainly

- No real reportable incident has occurred, so no notification has ever been submitted to an authority. The
  rehearsal is the only exercised evidence.
- The platform cannot submit to an authority. It tracks the clock and records the submission the owner makes.
- Sector-specific competent authority details are recorded per incident at notification time, not assumed here.
