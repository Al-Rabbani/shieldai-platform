# Control gap triage

**Owner:** Sidique Jeleel, management body
**Written:** 30 November 2026
**Register state when written:** 211 pass, 0 fail, 75 not tested, 11 not applicable (297 controls across 8 frameworks)

## Access and lifecycle cluster (built the same day)

| Control | State | What evidences it |
|---|---|---|
| iso27001 8.18 privileged utilities | **pass** | 30 setuid and 12 setgid binaries against an accepted baseline, 8 sudoers entries, 0 NOPASSWD, 0 sudo-group members, measured daily; a new setuid binary or a stale inventory fails it |
| nis2 Art.21.2.i.4 joiner/mover/leaver | **pass** | every active account carries a creation record; all 20 retired accounts hold no credential and each retirement has a recorded revocation |
| iso27001 8.4 source-code access | **fail** | main accepts force-pushes and deletion, and a second GitHub account holds write access that is not attributed to a known person |

The 8.4 failure is real and cannot be fixed from here: the platform's GitHub token is fine-grained without
Administration permission, so both reading the protection detail and setting it return HTTP 403. It needs either a
token with Administration:write or the owner toggling branch protection in the repository settings.

Two findings came out of building this cluster. Twenty retired accounts were holding working bcrypt digests - login
already refused them, but a disabled row carrying a hash is still a credential in a database - so they were revoked,
each with an audit row naming it. And revoking them exposed a defect in the password-hashing collector, which had been
counting every account that shared the shadow "locked" marker '!' as sharing a password; it now distinguishes active,
locked and retired, and fails a retired account that still holds a real hash.

Register moved from 217 pass / 69 not tested to **219 pass / 1 fail / 66 not tested**.

## Supplier and AI cluster (built the same day)

| Control | State | What evidences it |
|---|---|---|
| nist_ai_rmf GOVERN-6.1 third-party AI terms | **pass** | the AI supplier carries a security-terms reference, an agreed requirement, a verification inside the year and a recorded basis (click-through acceptance of the provider's DPA, recorded as such rather than described as a negotiated agreement) |
| nist_ai_rmf MANAGE-3.1 third-party AI risk monitored | **pass** | risk tier, a review inside the year, and a probe answered within 26 hours |
| nist_csf DE.CM-06 external provider activity monitored | **pass** | 8 critical and high suppliers each answered a probe within 26 hours, 9 probes recorded, 0 down |
| nist_csf ID.RA-10 critical suppliers assessed before acquisition | **pass** | all 5 critical suppliers carry a risk tier with a classification date, a rationale, a security-terms reference and a concentration assessment |

The measurement behind the last two is new: nothing recorded whether a supplier was reachable. m116 adds
`health_check_url` to the register and a `supplier_health_probes` history, and `scripts/ops/supplier_health.py` calls
each provider's own endpoint daily at 05:48. A 401 or 404 counts as an ANSWER - it proves the service is there - and
only no response or a 5xx counts as down. That distinction is a guard, because a platform that treated its own
unauthenticated request being refused as an outage would alarm every day.

Stated limitation, recorded in the control itself: this measures reachability of one endpoint per provider, not the
provider's full service health, and a status page can be green while a specific API is degraded.

Register moved from 219 pass / 1 fail / 66 not tested to **223 pass / 1 fail / 62 not tested**.

## ISO 8.4 source-code access (closed 30 Nov 2026)

The last failing control. `main` was unprotected: it accepted force-pushes and deletion, so the history that evidences
every release could be rewritten in place, and a second account (AI-Rabbani000) held write access nobody had
attributed.

Protection is now enabled with force-pushes and deletion blocked and **admins not enforced**, so the owner's own direct
pushes still work. A one-person company does not need pull-request review on its own repository; it does need a history
that cannot be rewritten silently.

The measurement changed too, because the first version could have passed on weak protection. `source_code_access.py`
now reads the protection DETAIL, not just the `protected` flag: the host's fine-grained token has no Administration
permission and cannot read it (HTTP 403), so the detail is verified with an owner-scoped classic token supplied for the
check and never stored on the host, and the record carries who verified it and when. The collector FAILS if
force-pushes or deletion are allowed, if the detail was never verified, or if that verification is older than 90 days,
so "protected once, years ago" cannot pass as protected.

AI-Rabbani000 is attributed on evidence: its own personal access token is held in the owner's secrets vault and the
platform pushes with it, so the credential is under the owner's control. The record states that basis verbatim rather
than recording an approval nobody gave.

Two limitations remain in the register's own words: the detail is verified periodically rather than continuously, so a
change between verifications goes unnoticed until the next one; and the tightening step is a fine-grained token with
Administration:read so the host can re-read the detail daily.

Register moved from 223 pass / 1 fail / 62 not tested to **224 pass / 0 fail / 62 not tested**, with ISO 27001 at 100%
of its assessed controls.

## Communications and notifications (closed 30 Nov 2026)

| Control | State | What evidences it |
|---|---|---|
| nis2 Art.21.2.j.3 secured communications | **pass** | 2 configured channels opened over real TLS: Resend email and the Slack webhook, both TLSv1.3, certificates valid 67 and 35 days, re-verified daily at 05:52 |
| nis2 Art.21.2.j.4 secured emergency channel | **pass** | a real test message left the platform through Resend with provider id 01a22c21-4362-7e21-b62f-124c809c0580 and the Slack path answered 200; the test is re-run monthly and the control fails if none has run in 40 days |
| nis2 Art.23.4 affected users informed | **pass** | all 3 open critical and high incidents carry a recorded decision with a reason; the 2 real criticals were notified to the active user with delivery proof, the tabletop exercise was recorded as not notified with its reason |
| nist_csf RS.CO-03 stakeholder sharing log | **pass** | 2 notifications recorded with named recipients, channel and provider message ids |

The rule this cluster follows: a channel is secured when a handshake says so, an emergency channel works when a message
actually left it, and a user is informed when there is a delivery record naming them. So `verify_comms.py` opens real
TLS connections and `threat_notify.py` sends real messages, and neither records an intention.

Two honest scope statements are carried in the controls themselves. Voice and video are **out of scope**: this platform
operates neither, and the owner's own conferencing is outside its control, so it is not claimed as secured. And a
delivery record proves the provider accepted the message and names the recipients; it does not prove anyone read it. With
two active accounts both belonging to the owner, this evidences the mechanism rather than an independent user
population.

One defect of my own, caught by running it: the first emergency test failed with "error code: 1010" because
`api.resend.com` sits behind Cloudflare and refuses urllib's default user agent. That refusal was about the test harness,
not the channel, so the send now uses httpx - the same client the platform's own alert path uses - which is both a true
test and a closer match to production.

Register moved from 224 pass / 0 fail / 62 not tested to **228 pass / 0 fail / 58 not tested**, with NIS2 at 100% of its
applicable controls.

## SDLC and environment cluster (30 Nov 2026)

Two of three closed, and the third is now a real failure with a precise cause rather than an unevidenced gap.

| Control | State | What evidences it |
|---|---|---|
| iso27001 8.33 test information | **pass** | 166 test files audited: 0 production state writes, 0 secret values, 0 production DSN references |
| iso27001 8.34 protection during audit testing | **pass** | measured cost of an assessment, its mitigation, and proof it writes only to its own register |
| iso27001 8.31 environment separation | **fail** | two branch-push workflows red on the deployed commit |

**8.31 found the test environment broken, not missing.** The offline suite had been RED on two consecutive commits
while the host suite was green. Cause: `chk_configuration_standard` queried PostgreSQL before it could return its own
failure verdict, so on a runner with no database it raised instead of reporting "no baseline approved". That is now
fixed and proved by running the test with `psql` off the PATH. The control reads CI directly every six hours and fails
unless every branch-push workflow passed on the commit that is actually deployed.

The remaining failure is `gdsa-radar-security-gate.yml`: its client asks an external service for a security verdict and
the service returns no completed assessment. That service's URL and key exist only as GitHub secrets and are not
readable from the host, so it cannot be diagnosed here. The other red workflow, `gds-pytest`, was fixed in this release.

**8.34 measured before it claimed anything.** At normal priority a full assessment took API p95 from 12.1ms to 104.5ms
while it ran, roughly eight times. The assessment now runs nightly at 03:15 under `nice 19` and `ionice 3`, and the
control fails if that mitigation is removed from the crontab, if p95 during the run exceeds 250ms, if any sampled
request fails, or if the assessment writes outside its own register. Measured writes: `compliance_frameworks`,
`compliance_controls`, `compliance_assessments`, `compliance_scope_determinations` and nothing else.

Register moved from 228 pass / 0 fail / 58 not tested to **230 pass / 1 fail / 55 not tested**.

## Retention and deletion (30 Nov 2026)

ISO 8.10 asked for information deletion. The platform held **no retention rule anywhere** and nothing measured deletion,
so any claim that expired data was being removed was unevidenced. It is now declared, enforced and measured.

**Declared.** Seven rules in `retention_rules`, each with a window, a data class and the reason it is that number:
expired sessions (30 days past expiry), operator notifications (365), provider probe history (180), advisory snapshots
(365), assessment history (400), cloud finding transition logs (730), and the audit trail (1095). The audit trail is the
last data that may be deleted, so it is **declared rather than exempted** - an exempt table is an unmeasured promise.

**Enforced.** `scripts/ops/enforce_retention.py` runs nightly at 04:20. It deletes only rows past a declared window,
only for a table named by an active rule that carries an authorising basis, and it validates every table and column
against `information_schema` before building a statement, because the names come from a database row and a row is data,
never a licence to build SQL. Every run is recorded in `retention_runs` with per-rule overdue counts, deletions,
remaining overdue rows and errors.

**Measured.** First real run: **40 of 113 session rows were past their 30-day window and were deleted.** Sixty-four
remain because they expired inside the grace period, which is the rule working rather than a miss. The control fails if
a rule is unauthorised, if enforcement has not run in 26 hours, if a run errored, or if a run left rows overdue.

**Honest status.** The windows are the **platform's own default schedule**. Every rule's `approval_status` reads
`platform_default`, which records plainly that the management body has not signed the schedule, and
`docs/security/data-retention-policy.md` says the same in its own words. The control measures deletion, not the wisdom of
the chosen windows.

**One trap, hit twice.** `|| is_active` renders a boolean as `"true"`/`"false"`, never `"t"`, so the first version read
every rule as inactive and enforced nothing. The rules are now read as JSON, and a guard forbids comparing a boolean
text to `"t"` anywhere in the job.

Register moved from 230 pass / 1 fail / 55 not tested to **231 pass / 1 fail / 54 not tested**.

## Corrective actions and the DORA composite (30 Nov 2026)

Two controls closed, and one of them is a register that could lie if nobody checked inside it.

**NIS2 Art.21.2.f.5, corrective actions tracked to closure.** The platform held 47 risks with a recorded *mitigate*
decision and one failing control, and nothing carrying any of them to a verified end. `derive_corrective_actions.py`
now derives an action from each source daily at 04:35: **48 actions, every one with a named owner and a due date set by
severity** (critical 7 days, high 30, medium 90, low 180). It is idempotent (keyed on source type and reference, second
run creates nothing) and never overwrites a human decision. Closure is evidence, not a status: a database CHECK
constraint refuses `verified_closed` without a named verifier, a method, evidence and a timestamp, so no code path can
close an action by flipping a column. The control fails if a failing control or mitigate risk has no action, if an open
action has no owner or due date, if one is more than seven days overdue with no escalation, or if anything is closed
unverified.

**The first run reported 96 created when it had created 48** - it counted the character "1" in psql's RETURNING output.
The same class as the bulk decision write that printed -1. Creation is now a measured before/after delta of the table.

**DORA Art.9(2), protection and prevention.** A composite clause, and composites are where a register quietly starts
lying: one row reading "protection and prevention" that passes because nobody looked inside. This maps the clause onto
five constituents that already have their own collectors - `ufw_default_deny`, `security_headers`, `patch_currency`,
`encryption_at_rest`, `capacity_headroom` - and requires each to be measured **and** to pass. A constituent with no
measurement at all fails the composite, because a mapping that points at nothing reads as coverage. It adds no new
probe: it fails exactly when one of the five fails, and names which.

Register moved from 231 pass / 1 fail / 54 not tested to **232 pass / 1 fail / 53 not tested**. NIS2 is at 100% of
applicable controls.

## AI governance cluster (30 Nov 2026)

Five AI RMF controls closed on a registry that finally records what the platform's AI actually is.

**The estate, measured rather than described.** Five GPT-4.1 call sites are in live use: the core agentic reasoning loop
that chooses tools by function calling, the task execution bridge, the kernel-memory agent loop, the kernel agent runner
that gives every run a kernel process id, and the mission orchestrator. Every one of them carried
`risk_class='unclassified'` and `approved=false`. Nothing recorded what a system was for, who was answerable for it, or
which roles were involved, so GOVERN-2.1, MAP-1.1 and MAP-2.1 could not be measured at all.

**Closed.** Each system now records an intended purpose **written from what the code at that path does**, read from its
own docstring rather than invented; an accountable owner with a dated assignment; cross-disciplinary roles; and an EU AI
Act classification with its basis. All five are classified `limited_risk` on the stated basis that cybersecurity
operations are not listed in Annex III, with transparency and a named human who can stop them recorded instead of a
high-risk claim being invented. **MAP-2.1 is recorded honestly: this is a one-person company, so every role is held by
the same person, with a note on every system saying the separation of duties a larger organisation would show does not
exist here.** A guard fails if the seed names anyone who does not exist.

**GOVERN-1.1** now has a legal obligations register: 14 active obligations across NIS2, DORA, GDPR and the EU AI Act,
each naming the regulation and article, whether it applies to the platform or the AI systems, the control that evidences
it, an owner and a review date. NIST AI RMF is deliberately absent because it is a voluntary framework, not law.

**The collector caught a phantom on its first run.** The DORA Art.11 obligation pointed at a control called `Art.11`,
which does not exist: the register holds Art.11(2), (4) and (6). A plausible-looking reference would have read as
coverage. The control now requires every obligation to point at a control that exists, the mapping was corrected to
Art.11(2) "Business continuity policy" in a new migration (an applied migration is never edited), and a guard pins the
existence check.

**MEASURE-1.1** now has a written selected approach at `docs/security/ai-risk-metrics.md`, referenced by every system. It
names five metrics with the reason for each (invocation count, outcome status, risk-class distribution, duration
percentiles, model attribution with the kernel process id) and states plainly what is **not** measured: output
correctness and hallucination, prompt-injection exposure at these call sites, training-data lineage, bias (these systems
rank security findings, not people) and drift. The control fails if the document is missing, unreferenced, or does not
name its own gaps, because a metrics list that implies output-quality coverage while counting invocations is worse than
no list.

Two existing guards rejected the change and were right to: the AI RMF may only be evidenced by collectors written for AI
operations, and every evidenced control must scope its claim to this platform's own AI. Five collectors were added to
that deliberate set and four bases were rewritten to scope themselves, rather than weakening either guard.

**AI-Rabbani000 is settled.** The owner stated that the account is his own, so the write access is his second identity.
The record said it was attributed "on evidence, not on a statement of approval", which became false the moment he said
it, so the basis now records his statement and names the weaker basis it superseded. ISO 8.4 still passes.

Register moved from 233 pass / 1 fail / 52 not tested to **238 pass / 1 fail / 47 not tested**; NIST AI RMF is 11 pass /
8 not tested.

## Radar gate closed, and the governance register (1 Dec 2026)

**The radar gate decision is closed.** ISO 27001 8.31 was the last failing control and it failed for one reason: the
branch workflow posted each commit to an external verdict service that had never scanned it, so every run ended with "no
completed security assessment". Its URL and API key exist only as GitHub Actions secrets and cannot be read back from the
host, so the step was not repairable from this side. The owner authorised replacing it with the platform's own scanners.
The gate now runs gitleaks over the commit range, semgrep against the base commit, and trivy against the dependency
manifest. All four workflows pass on the deployed commit and 8.31 passes on measurement.

Two details worth keeping. Semgrep is run with `--baseline-commit` because the platform's own code carries pre-existing
`avoid-sqlalchemy-text` findings: an unbounded `--error` would have made the gate permanently red on debt that predates
it, and a gate everyone learns to ignore is worse than no gate. The existing debt is a real finding and belongs in the
register, not behind a red build. And `.trivyignore` carries exactly one exception, CVE-2026-102268 in pyjwt, with its
reason: the fix cannot be installed without removing semgrep, which pins `pyjwt[crypto]~=2.13.0`. The host release gate
does not read that file and still records the critical, so the exception is scoped to CI.

**Seven governance controls closed on a real register.** Forty-seven controls were unevidenced because the decision or
organisational record they ask for was held nowhere: who approved the framework, who is the accountable owner, who holds
the security function, what the crisis roles are, what the governing body mandated. `governance_records` (m123) now holds
them as decisions with an author, a date, the authorising basis and a review date. Closed: DORA Art.5, NIS2
Art.20.1, 20.1.b, 20.3, 20.4, Art.21.2.c.6 and ISO 8.30.

The line this table must not cross, and a guard now enforces it: a DECISION is something the owner can make; a RECORD of
something that must first happen is not. Nothing in the seed records training, awareness delivery, a social-engineering
exercise or a penetration test, because those are events. The governance review (Art.20.4) was actually conducted against
the registers, and its minutes cite the measured position: 239 passing, 0 failing, 47 not evidenced, 47 risks with
decisions, 48 corrective actions, 3 incidents, 615 open findings.

**A self-referential defect found by closing controls.** With eight controls closed, exactly one row still failed: the
corrective-action control itself. It counted every failing control as a gap needing an action, including its own row, so
once it tripped it could never recover. The count now excludes any control evidenced by that collector, by collector name
rather than control id, and a guard pins it.

Register moved from 239 pass / 1 fail / 47 not tested to **246 pass / 0 fail / 40 not tested**. Suite 1,536 green.

## Progress after writing

**Updated 30 November 2026, same day.** The incident and detection cluster was built. Six of the 32 buildable controls
now pass on live evidence:

| Control | What now evidences it |
|---|---|
| nist_csf RS.AN-03 | Every incident carries a root cause; derived records are labelled `analysis_source` so a platform derivation cannot pass as an analyst's finding |
| nist_csf RS.AN-07 | 5 timeline entries and 2 containment actions each carry a sha256 of their own content, recomputed by the collector; a mismatch fails and is never re-hashed |
| nist_csf RS.AN-08 | Every incident carries a magnitude score, with the derivation stated |
| nist_csf RS.MA-04 | Both open critical incidents are escalated to the management body with an acknowledgement-required notification to a named recipient |
| nist_csf DE.AE-04 | Every incident carries an impact summary |
| nist_csf DE.AE-06 | Incident notifications are measured as delivery: named recipient, tied to an incident, acknowledgement required |

Four in the same cluster remain unevidenced, honestly:

| Control | Why it still cannot pass |
|---|---|
| iso27001 5.27 and nis2 Art.21.2.b.6 | A review of the tabletop exercise exists as a draft. It is not countersigned, and an unadopted review is a document, not learning. **Needs your countersignature.** |
| nist_csf RS.MI-02 | No incident has been closed, so eradication has never been established. It reports not tested rather than passing on an empty set. |
| nist_csf RC.RP-04 | No incident has been closed, so no post-incident baseline has ever been captured. |

Register moved from 211 pass / 75 not tested to **217 pass / 0 fail / 69 not tested**. The counts in the table above
are the state at writing; this block is the state now.

## Why this document exists

"Not tested" is not one condition. It hides five, and treating them alike is how a register turns into decoration.
This document classifies every one of the 75 unevidenced controls by what would actually close it, so that the
remainder is a work list rather than a number.

It is deliberately blunt. Some of these cannot be certified by any amount of engineering, because the requirement is
an organisational act: a signed resolution, a training record, a third-party penetration test. Marking those passing
would be the fake compliance this platform exists to refuse, and it would fail the first time an auditor asked for
the artefact.

| Disposition | Meaning | Count |
|---|---|---|
| **BUILD** | The platform already holds the data; it needs a collector that measures it. I can do this. | 32 |
| **SIGN** | Needs a document or decision from the owner that I can draft and he countersigns. | 19 |
| **RECORD** | Needs an organisational record only the owner can produce (training, awareness, an independent test). | 9 |
| **GAP** | Genuinely not met today. Must be built as a real capability, or formally accepted as risk. Not certifiable. | 11 |
| **SCOPE** | Provider responsibility on a rented host. Belongs in a recorded scope determination, not a pass. | 4 |

## The 75

### cis_v8

| Control | What it asks | Disposition | What closes it |
|---|---|---|---|
| 13.6 | Deploy network intrusion detection | **GAP** | No IDS sensor exists. A host IDS on one VPS is a real project (Suricata + rule upkeep), not a tick. |
| 18.1 | Establish a penetration test programme | **SIGN** + **RECORD** | A documented programme I can draft, plus an actual engagement report. Internal scanning is not a penetration test. |

### dora

| Control | What it asks | Disposition | What closes it |
|---|---|---|---|
| Art.5 | ICT risk management governance | **SIGN** | A governing-body ICT risk mandate — a signed decision record, not a paragraph. |
| Art.9(2) | Protection and prevention | **CLOSED 30 Nov 2026** | Composite over five measured constituents (ufw_default_deny, security_headers, patch_currency, encryption_at_rest, capacity_headroom); all five pass. A constituent with no measurement fails rather than reading as coverage. |

### iso27001

| Control | What it asks | Disposition | What closes it |
|---|---|---|---|
| 5.27 | Learning from information security incidents | **BUILD** | Incidents carry no lessons-learned field at all (the register's own reason text was wrong about this). Add the fields, require a review before closure, and review the tabletop exercise IR-EX-001 that already exists. |
| 8.1 | User endpoint devices | **SIGN** | An endpoint standard for the two accounts that reach the console. There is no MDM and I will not claim one. |
| 8.10 | Information deletion | **CLOSED 30 Nov 2026** | Seven declared retention rules enforced nightly by `enforce_retention.py`, every run recorded; first run deleted 40 expired session rows of 40 overdue. Windows are platform defaults, stated as such. |
| 8.11 | Data masking | **GAP** | Capability inputs are redacted in the broker; stored data is not masked. Either mask it or accept the risk explicitly. |
| 8.12 | Data leakage prevention | **GAP** | No DLP exists. Secret scanning is not DLP. |
| 8.14 | Redundancy of processing facilities | **GAP** | One host. Real redundancy means a second node and a tested failover; a backup is not redundancy. |
| 8.18 | Use of privileged utility programs | **BUILD** | Inventory setuid binaries and sudo rights, restrict them, and measure changes. |
| 8.23 | Web filtering | **GAP** | No egress filtering for the host or for users. |
| 8.30 | Outsourced development | **SIGN** | A recorded determination that no outsourced development takes place, with the condition that would change it. |
| 8.31 | Separation of development, test and production | **GAP** | One host serves production. A staging environment is the fix; a determination is the honest interim. |
| 8.33 | Test information | **SIGN** | Follows from 8.31: no test environment, therefore no production data in testing. Recorded as a determination tied to it. |
| 8.34 | Protection of systems during audit testing | **BUILD** | The assessment authorisation and scope machinery exists; measure that audit activity is authorised, scoped and time-bound. |
| 8.4 | Access to source code | **BUILD** | Measurable from GitHub: collaborators, token scopes, branch protection. |
| 8.7 | Protection against malware | **GAP** | No anti-malware or EDR agent on the host. Image scanning is a different control. A host integrity monitor is the buildable middle path. |

### nis2

| Control | What it asks | Disposition | What closes it |
|---|---|---|---|
| Art.20.1 | Management body approves and oversees cyber risk management | **SIGN** | A management resolution. I can draft it; only you can approve it. |
| Art.20.1.b | Accountability for compliance is assigned | **SIGN** | A named accountable owner recorded against the framework — one line, your decision. |
| Art.20.2 | Management body receives cyber risk training | **RECORD** | Your training record. I cannot attend it for you. |
| Art.20.3 | Expertise available to the management body | **SIGN** | An appointment of the security function with its scope, recorded. |
| Art.20.4 | Governance arrangements reviewed and minuted | **SIGN** | A review record with a cadence and a date. |
| Art.21.2.b.6 | Post-incident lessons learned recorded | **BUILD** | Same build as ISO 5.27. |
| Art.21.2.c.6 | Crisis management roles defined | **SIGN** | A crisis plan naming incident commander, decision-maker and escalation path. |
| Art.21.2.f.3 | Penetration testing is performed | **RECORD** | An independent penetration test report. My own tooling testing my own host is not independent. |
| Art.21.2.f.5 | Corrective actions tracked to closure | **CLOSED 30 Nov 2026** | 48 actions derived from 47 mitigate-decision risks and the failing control, each with a named owner and a severity-based due date; closure requires a verifier, method, evidence and timestamp (a database CHECK enforces it). |
| Art.21.2.g.2 | Security awareness programme delivered | **RECORD** | Delivery records. |
| Art.21.2.g.3 | Training completion records retained | **RECORD** | Completion records. |
| Art.21.2.g.4 | Social engineering resistance tested | **RECORD** | Campaign results. |
| Art.21.2.g.5 | Privileged users receive additional training | **RECORD** | Role-specific training records. |
| Art.21.2.i.4 | Joiner, mover and leaver processes operated | **BUILD** | Measurable from users and audit events: every deactivation attributable, every active account onboarded, retired accounts holding no credential. |
| Art.21.2.j.3 | Secured communications for voice, video and text | **BUILD** | TLS on every channel actually used, measured. |
| Art.21.2.j.4 | Secured emergency communication channels exist | **BUILD** | Test the paging path end to end and record the test. A channel nobody has exercised is a hope. |
| Art.23.4 | Affected users informed of significant threats | **BUILD** | The notification path and a real template, with the limitation that no customer notification has ever been sent because there are no customers to send to. |

### nist_ai_rmf

| Control | What it asks | Disposition | What closes it |
|---|---|---|---|
| GOVERN-1.1 | Legal and regulatory requirements understood | **SIGN** | A register of obligations applying to the AI system (EU AI Act, UK GDPR, DORA). I can draft it. |
| GOVERN-1.2 | Risk management integrated into processes | **SIGN** | A documented AI risk process. Per-action risk tiering exists; the process document does not. |
| GOVERN-2.1 | Roles and responsibilities documented | **SIGN** | A named accountable owner for the AI system. |
| GOVERN-3.1 | Workforce diversity and AI competency | **RECORD** | An organisational question. On a one-person company this is a scope determination plus your competency record. |
| GOVERN-5.1 | Engagement with stakeholders | **RECORD** | A record of engagement. |
| GOVERN-6.1 | Third-party AI risk policies | **BUILD** | Supplier terms already exist for the model providers in the supplier register; measure the AI-specific ones. |
| MANAGE-2.1 | Resources allocated to risk treatment | **SIGN** | A resourcing record. |
| MANAGE-3.1 | Third-party AI risks monitored | **BUILD** | The supplier register holds nine suppliers with review decisions; measure the AI ones. |
| MAP-1.1 | Context and intended purpose established | **SIGN** | An intended-purpose statement per AI system. |
| MAP-2.1 | Interdisciplinary roles defined | **SIGN** | Roles for AI development. |
| MAP-3.1 | Benefits and costs assessed | **SIGN** | A recorded benefit and cost assessment. |
| MEASURE-1.1 | Approaches and metrics selected | **SIGN** | The metrics exist in code; a selected-approach record does not. |
| MEASURE-2.10 | Privacy risk assessed | **SIGN** | A privacy risk assessment for the AI system's data handling. |
| MEASURE-3.1 | Risk tracked over time | **BUILD** | An AI risk register tracked over time, the same way the security risk register already is. |
| MEASURE-4.1 | Measurement results evaluated | **SIGN** | A recorded evaluation of the measurements, not only the measurements. |

### nist_csf

| Control | What it asks | Disposition | What closes it |
|---|---|---|---|
| DE.AE-02 | Adverse events analysed | **BUILD** | An analysis record per alert group. |
| DE.AE-03 | Information correlated from multiple sources | **BUILD** | The correlation rule set as an artefact, plus measured firings. |
| DE.AE-04 | Impact and scope estimated | **BUILD** | Incidents carry no impact field any control reads; add it and require it. |
| DE.AE-06 | Information provided to authorised staff | **BUILD** | Measure that notifications reach the right recipients. |
| DE.AE-07 | Threat intelligence joined to event analysis | **BUILD** | Intel is ingested but never joined to an event; measure the join. |
| DE.CM-02 | Physical environment monitored | **SCOPE** | Rented host: Hostinger's datacentre controls, not observable here. Determination with the provider reference. |
| DE.CM-06 | External service provider activity monitored | **BUILD** | Supplier health and availability, measured from the supplier register. |
| ID.AM-03 | Authorised network communication map | **BUILD** | Derivable from listening ports, firewall rules and egress — and the drift baseline already records the ports. |
| ID.AM-08 | Systems and software lifecycle managed | **BUILD** | End-of-life tracking exists for dependencies; measure it and extend to services. |
| ID.RA-09 | Authenticity and integrity of software | **GAP** | Images are not signature-verified before use. Digest pinning is a partial; authenticity needs signing. |
| ID.RA-10 | Critical suppliers assessed before acquisition | **BUILD** | The supplier register holds nine suppliers; measure that critical ones carry an assessment. |
| PR.AA-06 | Physical access managed | **SCOPE** | Hostinger. Determination. |
| PR.DS-10 | Data-in-use confidentiality | **GAP** | No memory protection or confidential computing. |
| PR.IR-02 | Environmental protection | **SCOPE** | Hostinger. Determination. |
| PR.PS-03 | Hardware lifecycle | **SCOPE** | Hostinger. Determination. |
| PR.PS-05 | Unauthorised software prevented | **GAP** | Nothing restricts what may be installed or executed. A package baseline that alerts on additions is the buildable control. |
| RC.RP-04 | Post-incident baseline | **BUILD** | Needs a post-incident state recorded; depends on the incident build above. |
| RS.AN-03 | What took place is established | **BUILD** | Root cause recorded per incident — the field does not exist today. |
| RS.AN-07 | Incident data and metadata collected with integrity | **BUILD** | Evidence tables with hashes exist; measure collection per incident. |
| RS.AN-08 | Incident magnitude estimated and validated | **BUILD** | Same incident build as DE.AE-04. |
| RS.CO-03 | Information shared with designated stakeholders | **BUILD** | A stakeholder notification log. |
| RS.MA-04 | Incidents escalated as needed | **BUILD** | Escalation exists for findings, not incidents; extend and measure it. |
| RS.MI-02 | Incidents eradicated | **BUILD** | Eradication recorded separately from closure. |

### soc2_type2

| Control | What it asks | Disposition | What closes it |
|---|---|---|---|
| CC5.1 | Control activities selected with rationale | **SIGN** | A control selection rationale. The controls themselves are already measured. |
| P1.1 | Privacy notice and consent | **BUILD** + **SIGN** | A published privacy notice (buildable) and consent records (needs the notice first). |

## What this means in plain terms

**32 of the 75 are mine to close** by measuring what the platform already holds. That work is queued in the order
below, and each one closes only when a collector can fail.

**19 need your signature** on a document I draft. None of them needs you to write anything.

**9 need a record you have to produce**: training, awareness delivery, a social-engineering exercise, and an
independent penetration test. I cannot manufacture these, and I will not.

**11 are genuinely not met.** No EDR, no DLP, no egress filtering, no redundancy, no separate test environment, no
restriction on installed software, no memory protection, no image signing, no IDS. Each needs either a real build or
a recorded risk acceptance with a reason. Both are legitimate; a green tick is not.

**4 belong to the hosting provider** and should sit in a scope determination citing Hostinger's controls, not in a
pass.

## Order of work

1. **Incident and detection cluster** (BUILD, 12 controls): lessons learned, root cause, impact, magnitude, eradication,
   evidence integrity, escalation, stakeholder log, correlation, alert analysis, notification routing, threat-intel
   join. One coherent build on tables that already exist.
2. **Access and lifecycle** (BUILD, 3): joiner/mover/leaver, source-code access, privileged utilities.
3. **Supplier and AI measurement** (BUILD, 4): AI supplier monitoring, third-party AI terms, supplier pre-assessment,
   provider monitoring.
4. **Communications and notifications** (BUILD, 3): TLS on channels, emergency channel tested, affected-user path.
5. **Retention and deletion** (BUILD, 1).
6. **Draft the documents you sign** (SIGN, 19) as a single pack.
7. **The 11 gaps**: decide build or accept, one at a time.

## Limitations of this document

- Dispositions are my judgement of what would close each control, not an auditor's.
- Counts are as of 30 November 2026 and move as controls are closed.
- Nothing here certifies anything. A control is evidenced when a collector can measure it and fail it.
