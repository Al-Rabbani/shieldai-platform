# Secure development lifecycle

Version: 1.0
Owner: Sidique Jeleel (management body)
Effective: 2026-11-30
Satisfies: nis2 Art.21.2.e.1, e.2, e.7, e.8; iso27001 8.25, 8.26, 8.27, 8.28

## What is enforced, not described

Every claim below is backed by a gate that fails the build or a collector that fails the control. Where something is
NOT implemented it says so, because a lifecycle document that overstates itself is worse than none.

| Practice | How it is enforced | Where |
|---|---|---|
| Tests before release | deploy runs the full suite and aborts on failure | `scripts/ops/deploy.sh` |
| Dependency pinning | 192 pins compared against the running environment; drift blocks the release | `check_requirements_drift.py` |
| Migration discipline | a misfiled or edited-applied migration fails the build | `tests/test_migration_filing.py` |
| Tenant isolation | 5 isolation tests plus 103 FORCE-RLS tables | `tests/` |
| Secret scanning | gitleaks over the tree and history | `scan_schedule_record.py` |
| Container scanning | trivy per image, worst-first before truncation | `rescan_container_images.py` |
| Component inventory (SBOM) | CycloneDX per release and per running image, stored and dated | `generate_sbom.py` |
| Remediation deadlines | severity deadlines computed from the SLA policy and breaches counted | `assess_compliance.py` |
| Vulnerability disclosure | published contact at `/.well-known/security.txt` | nginx config |

## Development requirements (iso 8.26, 8.28)

- No secret is committed. A credential found in history is rotated, not merely deleted from the working tree.
- Every database write runs under a bound tenant; row-level security is FORCEd on tenant tables, so an unbound
  session sees nothing rather than everything.
- Authorisation is enforced server-side in `Depends`, never by the client hiding a control.
- A failed read must not be presented as an empty result: a `.catch(() => [])` that turns an outage into "no
  findings" is a defect. 927 such sites remain and are pinned by a one-way ratchet (`test_no_silent_empty_lists.py`).
- Cryptography follows `docs/security/cryptography-policy.md`; approved algorithms only.

## Architecture principles (iso 8.27)

Single VPS, single tenant boundary, loopback-only datastores, nginx as the only ingress, no service reachable from
the internet except 80/443. Evidence is immutable where it matters: append-only audit trail, chain-of-custody on
incident evidence, closure evidence on every closed finding.

## Vulnerability handling (nis2 Art.21.2.e.2)

1. **Detect** - scheduled scanners (trivy, nuclei, semgrep, gitleaks, AWS posture, OSV) write findings into the
   register. A scanner that crashes must not read as a clean estate, so an empty result is treated as a failure.
2. **Triage** - every finding moves through the platform's 15-state lifecycle. A status is never flipped directly to
   closed; closure requires remediation evidence.
3. **Remediate** - within the severity deadline below, or accepted with a measured reason that names why a fix is not
   obtainable.
4. **Verify** - a closed finding carries `closure_evidence` describing the proof, not an assertion.
5. **Withdrawn components** - when an image or package leaves service, its findings are closed with proof that it is
   absent and not running (`resolve_withdrawn_image_findings.py`), which is how 305 findings against the withdrawn
   MinIO image were closed on 30 Nov 2026.

## Remediation deadlines (nis2 Art.21.2.e.8)

Computed from the SLA policy in `org_settings` and measured against each open finding's age:

| Severity | Deadline |
|---|---|
| Critical | 24 hours |
| High | 72 hours |
| Medium | 7 days |
| Low | 30 days |

A breach is counted, not excused. The collector fails if the SLA policy is unset, because an unset policy means
nobody can be late.

## Component inventory (nis2 Art.21.2.e.7)

A CycloneDX SBOM is generated per release for the application tree and for each running container image, stored under
`/var/lib/gds-sbom` with a manifest naming the git revision. The control fails if no SBOM exists, if the newest is
older than 30 days, or if a generated SBOM contains no components.

## Limitations, stated plainly

- There is no separate staging environment: tests run against the host's own database inside uniquely named scratch
  schemas. This is a real deviation from iso 8.31, not a design choice to be proud of.
- Security testing is internal. No independent third party has tested this platform, so cis_v8 18.1 and nis2
  Art.21.2.f.3 remain unevidenced.
- Static analysis (semgrep) is installed but its scheduled runner was lost in the 28 Nov rebuild and is being
  restored; until it runs nightly, secure-coding evidence rests on the gates above rather than on SAST.
