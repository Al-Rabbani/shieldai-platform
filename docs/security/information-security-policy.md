# GDS OS Information Security Policy

Version: 1.0
Owner: Sidique Jeleel, Global Digital Security (management body)
Effective: 2026-11-30
Review cadence: every 6 months, or on material change to the estate or to a regulatory obligation
Approval: issued by the platform under the owner's direction on 2026-11-30. The owner is the sole management
body of Global Digital Security; the approval record is held per document in `config/policies/policy-register.json`.
Until that record is countersigned the control "a documented information security policy is approved by the
management body" is reported as failed, not passed. The platform does not certify its own approval.

## 1. Scope

This policy governs the GDS OS platform operated by Global Digital Security: the API and worker processes, the
kernel gateway, the PostgreSQL database, the container services the platform depends on, the host it runs on, the
data it holds, and every person or machine principal that can reach any of them.

It applies to one operator today (the owner) and to any principal the owner later onboards, including MSSP tenant
administrators. It does not claim to cover systems Global Digital Security does not operate.

The security objectives are, in order: the confidentiality and integrity of customer and finding data, the
availability of the platform within its stated recovery objectives, the evidential integrity of the compliance
register, and the traceability of every action an agent or human takes.

## 2. Policy set

The security policy is this document plus the documents below. Each is versioned in git, carries an owner and a
review date, and is listed in `config/policies/policy-register.json`. A document that is not in the register is
not part of the policy set.

| Document | Path | Covers |
|---|---|---|
| Information security policy (this) | `docs/security/information-security-policy.md` | umbrella, roles, exceptions, review |
| Access control policy | `docs/security/access-control-policy.md` | roles, granting, privileged access, review and revocation |
| Acceptable use policy | `docs/security/acceptable-use-policy.md` | use of assets, credentials, AI tools, prohibited use |
| System security requirements | `docs/security/system-security-requirements.md` | per-component requirements for every deployed component |
| Secure development lifecycle | `docs/security/secure-development-lifecycle.md` | change control, gates, vulnerability handling |
| Cryptography policy | `docs/security/cryptography-policy.md` | approved algorithms, key custody |
| Data classification rules | `docs/security/data-classification-rules.md` | what is sensitive and how it is handled |
| Asset criticality rules | `docs/security/asset-criticality-rules.md` | how an asset is ranked |
| Risk analysis methodology | `docs/security/risk-analysis-methodology.md` | how a finding becomes a ranked risk |
| Disaster recovery plan | `docs/ops/disaster-recovery-plan.md` | RTO, RPO, restore order |
| NIS2 incident reporting | `docs/ops/nis2-incident-reporting.md` | statutory clocks and notification |
| Security awareness (SA-001) | `docs/training/security-awareness-SA-001.md` | the training module content |

## 3. Roles and responsibilities

- **Management body (owner).** Approves this policy set, accepts residual risk, owns the risk register, and is the
  approver for every exception. Approves anything the platform marks as requiring approval.
- **Platform operator (owner).** Runs the platform, responds to alerts, applies releases, and holds the
  credentials. Today this is the same person as the management body; that concentration is recorded as a
  limitation in section 6 rather than presented as a separation of duties.
- **The platform itself.** Enforces the technical controls this policy describes: row-level security, the approval
  gate, the capability allow-list, the finding lifecycle, the compliance register. Where a control cannot be
  measured the platform records `not_tested` with a reason; it never records a pass it cannot evidence.
- **Agents.** Act only through the governed tool gateway, under a named principal, with every decision written to
  `audit_events` and `capability_decisions`.

## 4. Exceptions

Any departure from this policy set is an exception and must be recorded, not agreed verbally.

1. **Request.** The requester states the policy clause, the asset, the reason, and the compensating control.
2. **Approval.** The management body approves. An exception without an approver is not an exception; it is a
   finding.
3. **Expiry.** Every exception carries an expiry date no more than 90 days out. It is re-justified or it lapses.
4. **Record.** Exceptions live in `finding_risk_acceptances` with `accepted_by`, `accepted_by_email`,
   `compensating_controls` and `expires_at`. An acceptance past its expiry that has not been revoked is a
   policy breach and is reported as one.
5. **Review.** Open exceptions are reviewed at every access review and at every policy review.

The collector for this section measures the live table, not the prose: it fails if any open acceptance lacks an
approver, lacks an expiry, or has passed its expiry without revocation.

## 5. Review and maintenance

Every document in the policy set carries a `last_reviewed` and a `next_review` date in the register. The review
cadence is 6 months. The compliance assessor runs on a schedule and reports any document whose `next_review` has
passed, so a stale policy becomes a visible failure rather than a silent one.

A material change means: a new component, a new regulatory obligation, a change to the tenant model, a change to
the authentication scheme, or an incident that shows the policy was wrong. A material change triggers an out-of-
cycle review of the affected documents and an increment of their version.

## 6. Limitations

Stated plainly, because a policy that hides its weaknesses cannot be audited:

- **One person holds every role.** Management body, operator and approver are the same human. There is no second
  pair of eyes on any approval, including this one. Compensation is evidential, not organisational: every decision
  is written to the audit trail and every control is measured by the platform.
- **Approval is a register field, not a workflow.** There is no separate approval workflow for documents. The
  register records who approved and when; the git history shows what changed. A reader must verify the register
  against the documents.
- **The policy set was written by the platform it governs.** That is a conflict of interest in principle. It is
  mitigated only by the fact that each document's claims are cross-checked against live measurements by a
  collector, so a document cannot assert an enforcement the platform does not have.
- **Coverage is the measured register, not the framework text.** Framework catalogues are partial (45 of 93 ISO
  Annex A controls are catalogued) and the NIS2 decomposition is the platform's own, not an official control list.
  It needs legal review before it is used in a regulatory statement.
