# Risk management framework

**Version:** 1.0
**Owner:** Sidique Jeleel, management body
**Review cadence:** 182 days
**Effective:** 30 November 2026

This is the framework NIS2 Art.21.1 asks for: an all-hazards approach covering **confidentiality**, **integrity** and
**availability**. It states how risk is scored, who owns it, how often it is looked at, and what the platform does and
does not measure. The register it governs is `risk_register`, populated by `scripts/ops/build_risk_register.py` from
the live estate rather than typed by hand.

## 1. Scope

The framework covers every asset the platform can observe: cloud accounts and resources, hosts and container images,
web applications and APIs, identities and credentials, suppliers, and the AI components the platform runs.

It covers all three security objectives rather than only breach risk:

- **confidentiality** — disclosure of tenant data, credentials, evidence or policy.
- **integrity** — unauthorised change to configuration, findings, audit records or deployed code.
- **availability** — loss of the API, the worker, the evidence store or the database, and the ability to restore it.

Out of scope, and recorded as such rather than silently omitted: physical and environmental risk to a data centre
the company does not own (the host is a rented VPS), and business-process risk in activities the platform has no
telemetry for.

## 2. Method

A risk is a technical condition on a named asset, scored on two axes. Both axes carry the evidence that produced
them, so a score can be argued with.

**Likelihood** comes from exploitation evidence, not from severity. Severity says how bad a defect would be if
someone used it; it says nothing about whether anyone is using it.

| Likelihood | Rule |
|---|---|
| 5 | at least one finding is listed in CISA KEV: exploitation is observed, not theoretical |
| 4 | EPSS at or above 0.10 |
| 3 | EPSS between 0.01 and 0.10, or CVSS at or above 7.0 with no EPSS signal |
| 2 | no KEV listing, EPSS below 0.01, no CVSS above 7.0 |
| 1 | reserved for a condition with no known exploitation path |

**Impact** comes from the worst finding present on the asset, raised one point where the asset answers on a public
URL:

| Impact | Rule |
|---|---|
| 5 | a critical finding is present |
| 4 | a high finding is present |
| 3 | a medium finding is present |
| 2 | only low findings are present |
| 1 | only informational findings are present |

**Inherent score** is likelihood multiplied by impact, from 1 to 25. No residual score is claimed, because no control
effectiveness has been measured per risk; claiming one would be an assumption dressed as arithmetic.

## 3. Appetite and tolerance

The management body's appetite is expressed as bands, and the bands decide how often a risk is revisited:

- **score 12 and above** — outside appetite. Reviewed every 30 days, and treatment must be decided before the review
  date. A critical finding on an internet-facing asset lands here.
- **score 6 to 11** — tolerated with a plan. Reviewed every 90 days.
- **score 5 and below** — accepted while monitored. Reviewed every 180 days.

Four treatments are recognised: **mitigate**, **accept**, **transfer**, **avoid**. The platform never selects one.
It scores the risk and leaves the treatment `undecided` until the owner records a decision, because a treatment
chosen by the platform would be the platform deciding what risk the business carries.

A recorded decision carries three things beside the treatment: **who** decided (`treatment_decided_by`), **when**
(`treatment_decided_at`) and the **words that authorised it** (`treatment_basis`). A treatment with no author is a
claim rather than a decision, so the register control fails one. The three columns are never written by the daily
re-score: only a person can decide, and only that person's record survives the next derivation.

## 4. Roles

- **Management body** (Sidique Jeleel) approves this framework, sets the appetite bands, and decides treatment on
  every risk outside appetite.
- **Risk owner** is recorded per risk. Ownership defaults to the management body until a risk is delegated, and the
  default is stated in the risk's own rationale so the register never implies a delegation that did not happen.
- **The platform** scores, records and reports. It does not accept risk.

## 5. Review cadence

- Each risk carries its own review date, set from its score band at scoring time.
- The register is re-derived daily by a scheduled job, which refreshes scores, closes risks whose findings are gone,
  and stamps `last_scored_at`. A register that has not been re-scored within 72 hours is treated as stale and fails
  its control, so a stopped job cannot look like a clean estate.
- This framework is reviewed every 182 days, or sooner if the appetite bands change.

## 6. Register mechanics

- One row per risk, keyed on a hash of category and asset, so re-scoring updates a row rather than duplicating it.
- `source_ids` records exactly which findings the risk was derived from, so the register reconciles with the estate:
  the finding count carried by open risks must equal the number of open findings, and the control fails when it does
  not.
- `treatment`, `treatment_plan`, `owner_email` and the three decision-record columns are written once, by a person
  or by `scripts/ops/decide_risk_treatments.py` acting on a stated instruction. A re-score never overwrites a
  management decision, and `decide_risk_treatments.py` only touches rows still at `undecided`.
- A risk whose findings are all resolved is closed, not deleted, so history survives.

## 7. Limitations

- **No financial quantification.** Risks are scored 1 to 25 on likelihood and impact, not in currency. A monetary
  estimate would require loss data the company does not hold.
- **No residual score.** Control effectiveness is not measured per risk, so only inherent risk is stated.
- **Derived from technical findings only.** A risk with no scanner signal, such as a contractual or insider risk,
  does not appear. The register is a floor, not a complete picture.
- **Single host.** Availability risk is scored from findings, not from a redundancy analysis, because there is no
  redundancy to analyse.
- **Asset granularity.** Findings are grouped by target, so a large image with many medium findings is one risk with
  a count rather than one risk per CVE. The count is recorded, and the rationale names it.
