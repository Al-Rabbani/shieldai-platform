"""ISO/IEC 27001:2022 Annex A — the controls this platform can actually evidence or explain.

WHY THIS IS A PARTIAL CATALOGUE AND SAYS SO. Annex A holds 93 controls: 37 organisational (5.1-5.37), 8 people
(6.1-6.8), 14 physical (7.1-7.14) and 34 technological (8.1-8.34). This file catalogues 45 of them: every technological
control, plus the access and incident/continuity organisational controls that the platform's own operation can answer
for. The remaining 48 are not catalogued at all rather than catalogued and left blank, because a row with no evidence
and no reason reads exactly like a control somebody assessed.

The people and physical themes are deliberately absent. GDS OS runs on a rented host in a data centre: it holds no
records of screening, disciplinary process, secure areas, cabling or equipment disposal, and inventing a basis for
them would be inventing a control environment that does not exist.

Reference set and titles follow the published Annex A structure. Control numbering, the theme boundaries and the
per-theme counts were checked against published reproductions of the standard on 21 Nov 2026 (isms.online and
advisera both give 93 controls across 5.1-5.37, 6.1-6.8, 7.1-7.14 and 8.1-8.34). The titles below are the Annex A
control names, not ISO 27002 implementation guidance.

A control is mapped to a collector ONLY where that collector genuinely evidences it. Where it is mapped, the basis
says what the collector measures. Where it is not, the basis says which artefact is missing. Nothing here is marked
passing by default: the collectors run against live data on every assessment.
"""

# (framework, ref, title, category, check_key or None, severity, mapping_basis)

_ACCESS = [
    ("5.15", "Access control", "access", "access_control_policy", "high",
     "Access rules are measured against the estate rather than asserted: role definitions carry explicit permission "
     "lists, every active account holds exactly one role, every role that requires MFA has enrolled holders, and a "
     "wildcard is confined to the owner's role as a documented exception. The policy states plainly that the owner's "
     "role holds the wildcard because the owner is also the operator."),
    ("5.16", "Identity management", "access", "unique_user_identity", "high",
     "Every account carries a unique email identifier and none is blank, so no two accounts are the same principal."),
    ("5.17", "Authentication information", "access", "password_hashing", "high",
     "Every account holds a distinct one-way bcrypt hash and none is stored in a recoverable form."),
    ("5.18", "Access rights", "access", "access_review", "high",
     "Measures whether standing access has actually been re-justified: completed reviews in the last 90 days and "
     "undecided review items."),
]

_INCIDENT = [
    ("5.24", "Information security incident management planning and preparation", "incident",
     "incident_response_plan", "high",
     "A response plan is versioned in the repository and incidents are recorded in the system, so the plan has "
     "somewhere to be exercised."),
    ("5.25", "Assessment and decision on information security events", "incident",
     "incident_severity", "high",
     "Measures whether recorded events carry a severity, which is the decision this control requires."),
    ("5.26", "Response to information security incidents", "incident", "incident_register", "high",
     "Measures the incident register: whether incidents are recorded, contained and closed with times attached."),
    ('5.27', 'Learning from information security incidents', 'incident', 'incident_review', 'medium', "chk_incident_review requires an incident review that the management body has countersigned. The platform can assemble a review from an incident's own timeline, investigation and containment records - one exercise review exists as a draft - but an uncountersigned review is a document, not learning, so the control reports that rather than passing. Stated limitation: the only completed record today is a tabletop exercise, and a review of an exercise is weaker evidence than a review of a production incident."),
    ("5.28", "Collection of evidence", "incident", None, "medium",
     "Not evidenced: chain-of-custody tables exist but no control evidences that evidence is collected to a "
     "defined standard."),
    ("5.29", "Information security during disruption", "continuity", None, "high",
     "Not evidenced: needs a plan for operating securely while disrupted. Backup existence is measured under 8.13 "
     "and restore under 5.30, which is not the same claim."),
    ("5.30", "ICT readiness for business continuity", "continuity", "backup_restore_tested", "critical",
     "A restore has been rehearsed from the recorded dump and the hash matched, so readiness is demonstrated rather "
     "than asserted."),
]

_TECHNOLOGICAL = [
    ("8.1", "User endpoint devices", "endpoint", None, "medium",
     "Not evidenced: no endpoint management exists for the workstations that reach the console."),
    ("8.2", "Privileged access rights", "access", "least_priv_db", "critical",
     "Measures whether the application's own database roles hold superuser or BYPASSRLS, which would make every "
     "row-level policy theatre."),
    ("8.3", "Information access restriction", "access", "tenant_isolation", "critical",
     "An unbound tenant read returns zero rows across every tenant table, and a synthetic tenant that owns nothing "
     "sees nothing."),
    ('8.4', 'Access to source code', 'appsec', 'source_code_access', 'high', "Measures four things: whether main accepts force-pushes or deletion, who holds direct write access, whether each write account is attributable to a known person, and how recently the protection DETAIL was verified. On 30 Nov 2026 main was NOT protected - it accepted force-pushes and deletion, so the history evidencing every release could be rewritten - and protection was enabled with force-push and deletion blocked and admins NOT enforced, so the owner's own direct pushes still work. The detail was verified with an owner-scoped classic token supplied for the check and not stored on the host; the host's fine-grained token has no Administration permission and cannot re-read it, so the collector FAILS if that verification is older than 90 days. AI-Rabbani000 holds write access and is attributed on the evidence that its own personal access token is held in the owner's secrets vault and the platform pushes with it, not on a statement of approval. Stated limitations: the detail is verified periodically rather than continuously, so a change to it between verifications would go unnoticed until the next one; and the tightening step is a fine-grained token with Administration:read so the host can re-read the detail daily."),
    ("8.5", "Secure authentication", "access", "mfa_enforced", "critical",
     "Measures MFA enforcement across accounts. It fails while accounts can authenticate without a second factor."),
    ('8.6', 'Capacity management', 'operations', 'capacity_headroom', 'medium', 'chk_capacity_headroom measures the headroom that capacity management depends on: load against core count, available memory, free disk and database connection use against max_connections, each with a floor that fails the control. Measured rather than planned. Stated limitation: headroom is compared with fixed thresholds and there is no demand forecast or automatic scaling, so this evidences capacity being watched, not capacity being planned.'),
    ("8.7", "Protection against malware", "endpoint", None, "high",
     "Not evidenced: no anti-malware or EDR agent runs on the host. Container image scanning is a different "
     "control (8.8)."),
    ("8.8", "Management of technical vulnerabilities", "vulnerability", "patch_currency", "critical",
     "Measures whether the running system is current with security patches, from the package state rather than a "
     "policy document."),
    ("8.9", "Configuration management", "config", None, "high",
     "Not evidenced: no configuration baseline is recorded, so drift cannot be detected. Deploys are gated, which "
     "is a different control (8.32)."),
    ('8.10', 'Information deletion', 'data', 'information_deletion', 'medium', "Deletion is declared, enforced and measured rather than promised. Seven retention rules cover the data classes the platform actually holds - expired sessions, closed notifications, provider probe history, advisory snapshots, assessment history, cloud finding status history and the audit trail - each with a window, a data class and the reason it is that number. scripts/ops/enforce_retention.py enforces them nightly at 04:20 and records every run in retention_runs, so the register reads counts rather than intent. First real run: 40 of 113 session rows were past their 30-day window and were deleted; 64 remain because they expired inside the grace period, which is the rule working rather than a miss. The audit trail is the LAST data that may be deleted, so its window is three years and nothing has reached it - declared rather than exempted, because an exempt table is an unmeasured promise. This control fails if a rule is unauthorised, if enforcement has not run in 26 hours, if a run errored, or if a run left rows overdue that it did not remove. Stated limitation: the windows are the platform's own default schedule and approval_status records that the management body has not signed it; the control measures deletion, not the wisdom of the chosen windows."),
    ("8.11", "Data masking", "data", None, "medium",
     "Not evidenced: capability inputs are redacted in the broker, but no control measures masking of stored data."),
    ("8.12", "Data leakage prevention", "data", None, "high",
     "Not evidenced: no DLP control exists. Secret scanning is not DLP."),
    ("8.13", "Information backup", "continuity", "backup_automated", "critical",
     "A scheduled backup exists and the newest dump is recent, so backups are produced without a human."),
    ("8.14", "Redundancy of information processing facilities", "continuity", None, "high",
     "Not evidenced: the platform runs on a single host. There is no redundancy and no control should imply it."),
    ("8.15", "Logging", "monitoring", "audit_log", "critical",
     "Measures the audit trail itself: whether events are being written and how stale the newest one is."),
    ("8.16", "Monitoring activities", "monitoring", "monitoring", "critical",
     "Measures whether monitoring exists and is wired to something that reacts, rather than a dashboard nobody "
     "reads."),
    ("8.17", "Clock synchronization", "operations", "clock_synchronization", "medium",
     "The collector reads the host's own time-sync state, so the ordering of every log entry rests on a measured "
     "fact rather than an assumption; a host whose clock has drifted fails it."),
    ('8.18', 'Use of privileged utility programs', 'access', 'privileged_utilities', 'medium', 'Measures the setuid and setgid surface of the host against an accepted baseline, plus the sudoers surface: entries, NOPASSWD grants and sudo-group membership. A binary appearing that the baseline does not contain fails the control, and so does an inventory older than 26 hours, because a stale inventory cannot see a change. Measured 30 Nov 2026: 30 setuid and 12 setgid binaries, 8 sudoers entries, 0 NOPASSWD, 0 sudo-group members. Stated limitation: the baseline is the state at first measurement, so a binary that was already present when the baseline was taken is trusted; it records change, not the absence of an initial compromise.'),
    ("8.19", "Installation of software on operational systems", "config", "software_installation", "high",
     "What may be installed is governed by apt's signature enforcement plus unattended security updates. The "
     "collector measures both, so a source that has switched verification off, or updates that are not being "
     "applied, fails the control."),
    ("8.20", "Networks security", "network", "ufw_default_deny", "critical",
     "The host firewall defaults to deny incoming, measured from the live rule set."),
    ("8.21", "Security of network services", "network", "ports_minimal", "high",
     "Measures which ports are actually reachable from the internet, not which ones a document says should be."),
    ("8.22", "Segregation of networks", "network", None, "high",
     "Not evidenced: everything runs on one host network with no segmentation between the API, the databases and "
     "the workers."),
    ("8.23", "Web filtering", "network", None, "low",
     "Not evidenced: no egress filtering exists for the host or for users."),
    ("8.24", "Use of cryptography", "crypto", None, "high",
     "Not evidenced as a whole: cryptography in transit is measured under NIS2 Art.21.2.h and encryption at rest "
     "under HIPAA 164.312(a)(2)(iv). This control is left unmapped rather than claiming either half twice."),
    ("8.25",
     "Secure development life cycle",
     "appsec",
     "sdlc_documented",
     "high",
     "A secure development lifecycle is documented and enforced: the release refuses to ship unless the suite passes, dependency pins match the running environment, migrations are correctly filed, and the silent-empty-list ratchet holds."),
    ("8.26",
     "Application security requirements",
     "appsec",
     "sdlc_documented",
     "high",
     "Application security requirements are executable gates, not prose: tenant isolation is FORCEd by row-level security on 103 tables and proven by isolation tests, authorisation is enforced server-side, and a read failure may not be presented as an empty result."),
    ("8.27",
     "Secure system architecture and engineering principles",
     "appsec",
     "sdlc_documented",
     "high",
     "Secure architecture principles are documented and followed: single VPS, loopback-only datastores, nginx as the only ingress, append-only audit trail, and chain-of-custody on incident evidence. Limitations stated."),
    ("8.28",
     "Secure coding",
     "appsec",
     "sdlc_documented",
     "high",
     "Secure coding is enforced by scanning and by construction: gitleaks over tree and history, trivy per image, semgrep installed, cryptography restricted by policy and measured by collector. Limitation: the nightly SAST runner was lost in the 28 Nov rebuild and is being restored."),
    ("8.29",
     "Security testing in development and acceptance",
     "appsec",
     "release_testing",
     "high",
     "Security testing before acceptance is enforced by the release itself: the deploy runs the full suite and aborts on failure, so a change that breaks a guard cannot ship. Measured from the gate wiring and the test functions it executes, not from a policy statement."),
    ('8.30', 'Outsourced development', 'appsec', 'gov_outsourcing_determination', 'medium', "A determination that no development is outsourced, recorded in the governance register: all code is written in-house by the owner with AI assistance and committed under the owner's account, no third party develops, reviews or maintains any part of it, and the AI models used at runtime are a purchased service that executes no code change and cannot commit. The determination states what would re-test it, so it is a decision that can expire rather than a permanent assertion. A control about outsourced development can be answered honestly by recording that none takes place; leaving it blank implies a risk nobody considered, and asserting monitoring that does not happen would be worse."),
    ('8.31', 'Separation of development, test and production environments', 'config', 'environment_separation', 'high', "Three environments exist and are genuinely apart: development is the Base44 sandbox and GitHub, testing is GitHub's own runners with their own credentials and no production data, production is this VPS reached only through the gated release. The measurable part is the part that rots: every push-triggered workflow must have a SUCCESSFUL run on the commit actually deployed, and the control fails if any is failing, still running, or has never run on that commit. This was found broken on 30 Nov 2026 - the offline suite had been RED on two consecutive commits while the host suite was green, because one collector queried PostgreSQL before it could return its own failure verdict; that defect is fixed and the offline suite is the evidence it stays fixed. Stated limitations: there is NO staging environment that mirrors production, so a release goes from a green suite straight to production; and CI is offline (no PostgreSQL), so database behaviour is exercised only by the release gate on the host."),
    ("8.32", "Change management", "config", "deploy_gated", "high",
     "Deploys refuse a dirty tree, run migrations, restart, smoke test and roll back on failure, so change is "
     "controlled by the pipeline rather than by intention."),
    ('8.33', 'Test information', 'data', 'test_information', 'medium', 'The strongest protection for test information is not needing production data at all. The test tree is audited for the three ways that breaks: a test writing to a production state path, the actual value of a configured secret appearing in test code, or a test pointing at the production database. Measured 30 Nov 2026 across 166 test files: ZERO production state writes, ZERO secret values (the values of RESEND_API_KEY, JWT_SECRET_KEY, CI_GATE_API_KEY and GITHUB_TOKEN are compared and never stored), ZERO production DSN references. Ten files reference production paths or hosts, and that is expected and correct - they ASSERT that a cron line sources /opt/.env or that a manifest points at the production host; reading a path string is not using production data. Stated limitation: this is a static audit of the tree that ships, re-run daily; it does not observe what a running test process touches at runtime.'),
    ('8.34', 'Protection of information systems during audit testing', 'operations', 'audit_impact', 'medium', "Measured, not promised. On 30 Nov 2026 a full assessment at normal priority took API p95 from 12.1ms to 104.5ms while it ran - roughly eight times - so the assessment now runs nightly at 03:15 Europe/Dublin under nice 19 and ionice 3, and this control FAILS if that mitigation is removed from the crontab, if API p95 during the run exceeds 250ms, if any sampled request fails, or if the assessment writes to any table outside its own register. The assessment was also shown to write ONLY to compliance_frameworks, compliance_controls, compliance_assessments and compliance_scope_determinations - it audits operational data without writing to it. Stated limitations: latency is sampled on loopback against /health, which measures the API but not every user path; the measurement is re-run monthly rather than continuously, so a change to the assessment's cost between runs would be caught at the next run; and the nightly window is off-peak but the platform has no separate maintenance window concept beyond that."),
]

ISO27001 = (
    [(ref, title, cat, check, sev, basis) for ref, title, cat, check, sev, basis in _ACCESS]
    + [(ref, title, cat, check, sev, basis) for ref, title, cat, check, sev, basis in _INCIDENT]
    + [(ref, title, cat, check, sev, basis) for ref, title, cat, check, sev, basis in _TECHNOLOGICAL]
)

CATALOGUE = [("iso27001", ref, title, cat, check, sev, basis)
             for ref, title, cat, check, sev, basis in ISO27001]

# The standard's own structure, so a test can assert this file has not drifted from it.
THEMES = {
    "5": ("Organizational", 37),
    "6": ("People", 8),
    "7": ("Physical", 14),
    "8": ("Technological", 34),
}
OFFICIAL_CONTROL_COUNT = sum(count for _, count in THEMES.values())  # 93
