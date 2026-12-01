# Governance Review: 1 December 2026

**Management body:** Sidique Jeleel, president, Global Digital Security (sole director)
**Reviewer:** the same, supported by the platform registers
**Position reviewed:** 1 December 2026, 00:30 UTC
**Next review:** 1 March 2027

## Why this document exists

NIS2 Art.20(4) asks the management body to review the risk management measures it approved. A review that recites a
dashboard is not a review. This one records what the registers said on the date, what was decided, and what remains
unevidenced, so a later reader can see the reasoning rather than only the outcome.

## The position, read from the registers

| Measure | Figure at review | Source |
|---|---|---|
| Controls passing | 239 | compliance register, daily assessor |
| Controls failing | 0 | same |
| Controls not evidenced | 47, each with its own written reason | same |
| Controls not applicable | 11, each with a written scope determination | same |
| Risks in the register | 47, every one with a recorded mitigation decision, author and plan | risk register |
| Corrective actions | 48 open, each with a named owner and a severity-based due date | corrective action register |
| Incidents | 3 total: 2 open, 1 contained | incident register |
| Open scanner findings | 615 | security findings |

The single failing control carried into this period was ISO 27001 8.31, separation of environments. It failed for one
reason: a branch workflow asked an external service for a security verdict and that service had never scanned the
commit, so the workflow failed on every push. A test environment that cannot run is not a separated test environment.

## What was decided

**The external CI verdict service was replaced by the platform's own scanners.** The service's URL and API key exist
only as GitHub Actions secrets and cannot be read back from the host, so the step could not be repaired from this side.
The replacement runs gitleaks over the commit range, semgrep against the base commit so pre-existing debt does not block
every release, and trivy against the dependency manifest with one documented exception. All four workflows passed on the
deployed commit and 8.31 now passes on measurement rather than on a claim.

**One vulnerability exception was accepted and written down.** CVE-2026-102268 in pyjwt 2.13.0 has a fix that cannot be
installed without removing the static analyser this gate depends on. The exception is recorded in `.trivyignore` with
its reason; the host release gate does not read that file and still records the critical, so the exception is scoped to
CI and is not a platform-wide suppression.

**No control was marked passing to reduce the not-evidenced count.** The 47 that remain unevidenced are a named list,
and the body accepted them as a known position rather than an unknown one.

## What remains unevidenced, and why

The 47 fall into four groups, and only one of them is within the platform's power to close by measurement:

1. **Records only the owner can produce** (training, awareness delivery, role-specific training, a social-engineering
   exercise, an independent penetration test report). These are events. Recording them before they happen would be
   fabricating evidence, which is the one thing this register exists to prevent.
2. **Capability gaps that are genuinely unmet** (no EDR or anti-malware agent, no DLP, no egress filtering, no host
   redundancy, no network IDS, no image signing, no install restriction). Each says so in writing.
3. **Physical and environmental controls that belong to the hosting provider** (Hostinger), which are a scope
   determination, not a platform control.
4. **Governance and organisational records**, which this review closed where a decision was genuinely available: the
   ICT risk mandate, the approval of the measures, the accountable owner, the security function, the crisis roles, the
   outsourcing determination, and this review itself.

## Standing limitations the body noted

- The company has no deputy and no separate security team. The security function, the accountable owner and the crisis
  lead are the same person. This is recorded, not disguised.
- There is no staging environment that mirrors production, so a release goes from a green suite to production.
- The platform measures what it can observe. Where a control depends on an event that has not occurred, the register
  says so rather than inferring a pass from the absence of a failure.
