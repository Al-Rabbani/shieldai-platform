# AI Privacy Assessment

**Owner:** Sidique Jeleel · **Assessed:** 1 December 2026 · **Review:** 1 June 2027
**Scope:** the five GPT-4.1 call sites in live use. Nothing here covers a customer's AI estate.

## What personal data reaches the AI systems

The platform's agents reason over security data. That data is not personal data by design, but it carries identifiers:

| Data reaching the model | Personal data? | Where it comes from |
|---|---|---|
| Security finding titles, CVE ids, asset names | No | `security_findings` |
| Asset owner email addresses | **Yes** — an identifiable person | `security_findings`, `risk_register.owner_email` |
| Account names, role names, login events | **Yes** — an identifiable person | `users`, `audit_events` |
| Compliance control text and verdicts | No | `compliance_assessments` |
| Supplier contact details | **Yes** — where recorded | supplier records |

Measured on 1 December 2026: 2,339 findings and 615 open findings, each carrying an asset and, where assigned, an
owner email. The register holds 47 risks attributed to `president@globaldigitalstreams.com`. In practice the personal
data reaching a model is a small set of work email addresses attached to security work.

## What is done about it

- **Redaction at the broker.** Capability inputs are redacted before a model call, so raw identifiers are not passed
  wholesale. This is measured under the data-masking control, which currently reports that redaction exists at the
  broker but masking of stored data is NOT measured.
- **No special-category data.** The platform holds no health, biometric, political, religious or criminal-offence data
  about any person. If that changes, this assessment is void until redone.
- **No training on platform data.** The models are called through an external API; the platform does not fine-tune or
  train on its own data.
- **Retention.** AI-related records carry declared retention windows enforced nightly, including the invocation records
  themselves.
- **Access.** Invocation records and findings are under forced row-level security per tenant.

## Risks accepted or open

1. **No DPIA is recorded against any of the five systems.** That is the gap this document begins to close, and each
   system carries an open privacy risk in the AI risk register until this assessment is adopted against it.
2. **Data leaves the platform.** Reasoning happens on an external API, so findings and the email addresses attached to
   them leave the host. The lawful basis relied on is legitimate interest in securing the platform; no processor
   agreement specific to this use has been recorded with the model provider.
3. **The redaction is not measured on stored data.** It is enforced at the broker and unproven at rest.
4. **No data-subject request has ever been exercised** against the AI records, so the deletion path has not been run.

## Determination

Processing is proportionate for a security platform: identifiers are incidental to the security content, no
special-category data is involved, and the volume of personal data is small. It is not without risk, and the four items
above are open rather than closed. This assessment is adopted as the recorded privacy assessment for the five systems;
the risks it names remain in the register until they are actually treated.
