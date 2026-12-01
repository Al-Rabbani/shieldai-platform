"""NIST Cybersecurity Framework 2.0 — the operational subcategories this platform can answer for.

Reference set: the CSF 2.0 Core as published in NIST CSWP 29. Subcategory identifiers and their wording were extracted
from that publication on 21 Nov 2026 (pdftotext of nvlpubs.nist.gov/nistpubs/CSWP/NIST.CSWP.29.pdf), giving 106
subcategories across 22 categories, and the per-category membership was cross-checked against an independent mirror of
the framework (csf.tools), which agrees on every category checked.

WHY 67 OF 106. This file catalogues the operational subcategories: all of Identify-Asset (7), Identify-Risk Assessment
(10), Protect (22), Detect (11), Respond (13) and Recover-Recovery Plan (6). The Govern function (31) and Identify-
Improvement (4) are not catalogued, and neither is Protect-Awareness and Training (2) or Recover-Communication (2),
because they are governance, workforce and communication artefacts: policies, oversight records, training completion,
stakeholder notification logs. GDS OS holds none of them, and a row that says "not evidenced" 39 times is a document
pretending to be an assessment.

A subcategory is mapped to a collector ONLY where the collector genuinely measures it. Eighteen are mapped; the other
forty-nine state which artefact is missing. Nothing here is marked passing by default.
"""

# (ref, title, category, check_key or None, severity, mapping_basis)

_ID_AM = [
    ("ID.AM-01", "Inventories of hardware managed by the organization are maintained", "inventory",
     "asset_inventory", "high",
     "cloud_assets holds every discovered resource per provider with a last-seen time, so the inventory is the "
     "measured table rather than a claim about one."),
    ("ID.AM-02", "Inventories of software, services, and systems managed by the organization are maintained",
     "inventory", 'asset_inventory', "high",
     "The cloud inventory is measured for completeness and freshness: 145 assets across the discovered providers, "
     "and the collector fails when any asset has not been seen for 30 days, so a stale inventory cannot keep passing."),
    ('ID.AM-03', "Representations of the organization's authorized network communication and internal and external network data flows are maintained", 'network', 'network_flows', 'medium', "Measured against the authorised map in network_flows: scripts/ops/network_map.py reads the host's actual listening sockets and fails when one is not listed, so a map generated from whatever is running cannot pass; each inbound flow names the configuration that requires it, wildcard binds are classified by whether the firewall admits the port rather than assumed public, and egress destinations are inventoried from the runtime code that names them. Egress is inventoried but not enforced, because a URL literal is not proof of a call. The measurement must be under 26 hours old."),
    ("ID.AM-04", "Inventories of services provided by suppliers are maintained", "inventory",
     "supplier_inventory", "medium",
     "The supplier register (m097) records every provider, the service it supplies and the data classes it "
     "touches, so the inventory is the measured table rather than a claim about one."),
    ("ID.AM-05", "Assets are prioritized based on classification, criticality, resources, and impact on the mission",
     "inventory", 'asset_prioritisation', "high",
     "Every cloud asset carries a criticality tier and the rule that produced it, derived from its resource category and known internet exposure by a deterministic scorer, and the collector refuses partial coverage or a single tier in use."),
    ("ID.AM-07",
     "Inventories of data and corresponding metadata for designated data types are maintained",
     "inventory",
     "data_inventory",
     "high",
     "Every table in the platform is inventoried with a classification and the rule that produced it, from a deterministic classifier documented in docs/security/data-classification-rules.md. A table that matches no rule is recorded as unclassified rather than assumed harmless, and the collector fails when any table is missing from the inventory or when the classes stop discriminating."),
    ('ID.AM-08', 'Systems, hardware, software, services, and data are managed throughout their life cycles', 'inventory', 'component_lifecycle', 'medium', "Measured from the component lifecycle register: scripts/ops/lifecycle_register.py detects each component's actual version on the host and sources its end-of-life date from endoflife.date, storing the URL and fetch time so every date is re-derivable; the register must be under 26 hours old, cover every component including those whose lifecycle cannot be sourced, and carry a migration plan with owner and target date for anything past end of life. Being past end of life with a plan still passes because this control asks whether lifecycle is tracked, and the verdict names what is running unsupported rather than implying the estate is fully supported."),
]

_ID_RA = [
    ("ID.RA-01",
     "Vulnerabilities in assets are identified, validated, and recorded",
     "vulnerability",
     "vuln_recorded",
     "critical",
     "Vulnerabilities are recorded with the scanner that found them and a severity from a fixed classification, and the collector fails when the register has not been fed in 30 days or when every finding comes from a single scanner. Measured: 2,339 findings across multiple scanners."),
    ("ID.RA-02", "Cyber threat intelligence is received from information sharing forums and sources", "vulnerability", 'threat_intel_ingested', "high",
     "Intelligence is pulled live from two authoritative sources - the CISA known-exploited list and FIRST EPSS - and every fetch is recorded with its timestamp, entry count and any error, so a quiet feed cannot read as a clean estate."),
    ("ID.RA-03", "Internal and external threats to the organization are identified and recorded", "risk", 'threat_intel_correlated', "high",
     "Stored advisories are matched against this estate's own findings and the match count is written to the finding, so external threats are recorded against real assets rather than held as a general list."),
    ("ID.RA-04", "Potential impacts and likelihoods of threats exploiting vulnerabilities are identified and recorded",
     "risk", 'risk_enriched', "high",
     "Likelihood is measured per finding by EPSS and severity by CVSS, and impact is measured per asset by criticality tier. Limitation stated plainly: the two dimensions are measured but not yet multiplied into a single per-finding score."),
    ("ID.RA-05", "Threats, vulnerabilities, likelihoods, and impacts are used to understand inherent risk and inform "
     "risk response prioritization", "risk", 'risk_register', "high",
     "risk_register scores every asset on two measured axes: likelihood from exploitation evidence (KEV listing, "
     "EPSS, then CVSS) and impact from the worst finding present, raised where the asset answers on a public URL. "
     "The product is an inherent score per asset that prioritises the review window, so severity bands are no "
     "longer standing in for a risk calculation."),
    ("ID.RA-06", "Risk responses are chosen, prioritized, planned, tracked, and communicated", "risk", 'risk_register',
     "high",
     "Every open risk carries a recorded treatment with the author, the timestamp and the words that authorised it, "
     "a treatment plan, a score-derived priority and a review date, and the register is re-derived daily so progress "
     "is tracked rather than assumed. Stated limitation: communication is the owner's view of the register itself, "
     "not a distribution to a wider stakeholder list."),
    ('ID.RA-07', 'Changes and exceptions are managed, assessed for risk impact, recorded, and tracked', 'risk', 'change_control', 'high', "release_records holds one row per release keyed on the commit sha: files, insertions, deletions, the areas touched, a risk classification derived from those areas, each scanner's status and counts, and the criticals carried versus introduced. A record is marked promoted only after smoke passes, and chk_change_control fails when the running code's sha has no promoted record, so a change cannot ship unrecorded. docs/security/change-and-release-control.md states the classification, the blocking rules, the exception path and the limits."),
    ("ID.RA-08", "Processes for receiving, analyzing, and responding to vulnerability disclosures are established",
     "vulnerability", 'disclosure_channel', "high",
     "docs/security/vulnerability-disclosure-policy.md states the scope, the reporting route, the 3-day and 10-day "
     "commitments, the handling path (report becomes a scored finding, remediated and re-tested) and the limits, and "
     "the collector proves it end to end: three hostnames serve a valid RFC 9116 security.txt over TLS, its Policy "
     "URL resolves to the published page, and the Expires date is at least 30 days out. Stated limitation: intake is "
     "a mailbox read by a person, so a missed mail is not detected."),
    ('ID.RA-09', 'The authenticity and integrity of hardware and software are assessed prior to acquisition and use', 'supplychain', 'image_signatures', 'high', "Measured from the signed digest record: scripts/ops/verify_image_signatures.py re-derives each running container's image identity from docker, checks the digest against the one that was approved, and verifies a cosign signature over the exact identity bytes; the daily record at /var/lib/gds-image-signatures.json must show every running container verified and be under 26 hours old, and an image whose digest changed under the same tag fails. Stated limitation: the signatures are this platform's own key against a digest, not publisher signatures, because the registries offer none for images pulled by tag."),
    ('ID.RA-10', 'Critical suppliers are assessed prior to acquisition', 'supplychain', 'supplier_pre_assessment', 'high', 'A critical supplier must have been assessed before it was relied on, and the assessment is the classification: a risk tier with the date it was decided, a rationale for why it is critical, a security-terms reference, and a concentration assessment saying what happens if it is lost. A critical supplier missing any of those was adopted rather than assessed. Measured 30 Nov 2026: 5 critical suppliers, all five complete.'),
]

_PR_AA = [
    ("PR.AA-01", "Identities and credentials for authorized users, services, and hardware are managed by the "
     "organization", "access", "unique_user_identity", "high",
     "Every account carries a unique email identifier and none is blank, so no two accounts are the same principal."),
    ("PR.AA-02",
     "Identities are proofed and bound to credentials based on the context of interactions",
     "access",
     "mfa_enforced",
     "high",
     "Identities are proofed and bound to credentials: human accounts must hold a second factor and credentials are stored as bcrypt digests, measured per account rather than declared."),
    ("PR.AA-03", "Users, services, and hardware are authenticated", "access", "auth_declared", "critical",
     "Every published OpenAPI operation declares a security scheme, so no endpoint ships unauthenticated by "
     "omission."),
    ("PR.AA-04",
     "Identity assertions are protected, conveyed, and verified",
     "access",
     "identity_assertions",
     "high",
     "Identity assertions are protected in transit and bounded in time: session cookies are issued Secure, HttpOnly and SameSite=lax - proved on a live login on 30 Nov 2026, not inferred from source - every session carries an expiry, refresh tokens are stored only as hashes, and 52 revocations are recorded. Limitation stated plainly: access tokens are stateless JWTs verified by signature, so revocation is enforced when the refresh token is checked and rotated, not on every request; a live access token remains valid until it expires."),
    ("PR.AA-05", "Access permissions, entitlements, and authorizations are defined in a policy, managed, enforced, and "
     "reviewed, and incorporate the principles of least privilege and separation of duties", "access",
     "access_review", "critical",
     "Measures whether standing access has actually been re-justified: completed reviews in the last 90 days and "
     "undecided review items."),
    ("PR.AA-06", "Physical access to assets is managed, monitored, and enforced commensurate with risk", "access",
     None, "medium",
     "Not evidenced: the platform runs on a rented host and holds no physical access records."),
]

_PR_DS = [
    ("PR.DS-01", "The confidentiality, integrity, and availability of data-at-rest are protected", "data",
     "encryption_at_rest", "critical",
     "Measures volume encryption from the host's own block devices. It fails while the database volume is plain "
     "ext4."),
    ("PR.DS-02", "The confidentiality, integrity, and availability of data-in-transit are protected", "crypto",
     "tls_hsts", "critical",
     "HSTS with includeSubDomains and a long max-age on the public API evidences enforced encryption in transit."),
    ("PR.DS-10", "The confidentiality, integrity, and availability of data-in-use are protected", "data", None,
     "medium",
     "Not evidenced: no memory-protection or confidential-computing control exists."),
    ("PR.DS-11", "Backups of data are created, protected, maintained, and tested", "continuity",
     "backup_restore_tested", "critical",
     "A restore has been rehearsed from the recorded dump and the hash matched, so the backup is tested rather than "
     "assumed."),
]

_PR_PS = [
    ("PR.PS-01",
     "Configuration management practices are established and applied",
     "config",
     "config_managed",
     "high",
     "Configuration management is practised, not documented: nginx, supervisor and cron configuration are versioned in the repository and installed from it by every release, and a dependency drift gate blocks a release whose pinned packages do not match the running environment."),
    ("PR.PS-02", "Software is maintained, replaced, and removed commensurate with risk", "vulnerability",
     "patch_currency", "critical",
     "Measures pending package updates from the host's own package state, including how many are security updates."),
    ("PR.PS-03", "Hardware is maintained, replaced, and removed commensurate with risk", "operations", None, "medium",
     "Not evidenced: hardware lifecycle is the hosting provider's responsibility and is not tracked here."),
    ("PR.PS-04", "Log records are generated and made available for continuous monitoring", "monitoring", "audit_log",
     "critical",
     "Measures the audit trail itself: whether events are being written and how stale the newest one is."),
    ("PR.PS-05", "Installation and execution of unauthorized software are prevented", "config", None, "high",
     "Not evidenced: nothing restricts what may be installed or executed on the host."),
    ("PR.PS-06", "Secure software development practices are integrated, and their performance is monitored throughout "
     "the software development life cycle", "appsec", 'deploy_gated', "high",
     "Secure development practice is enforced at the release boundary: the deploy refuses a dirty working tree, runs a smoke gate, and the test suite must be green before shipping, so the practice is integrated into the pipeline rather than documented separately from it."),
]

_PR_IR = [
    ("PR.IR-01", "Networks and environments are protected from unauthorized logical access and usage", "network",
     "ufw_default_deny", "critical",
     "The host firewall defaults to deny incoming, measured from the live rule set."),
    ("PR.IR-02", "The organization's technology assets are protected from environmental threats", "operations", None,
     "low",
     "Not evidenced: environmental protection is the hosting provider's responsibility and is not evidenced here."),
    ("PR.IR-03", "Mechanisms are implemented to achieve resilience requirements in normal and adverse situations",
     "continuity", "backup_offhost", "high",
     "A recent encrypted copy held at a second provider is an isolated copy, so recovery does not depend on the host "
     "surviving."),
    ("PR.IR-04",
     "Adequate resource capacity to ensure availability is maintained",
     "operations",
     "capacity_headroom",
     "medium",
     "Headroom is measured on the host each run: load average against core count, available memory, free disk and database connections against max_connections. The collector fails when disk drops below 15% free, memory below 10% available, load exceeds the core count, or connections pass 80% of the limit."),
]

_DE_CM = [
    ("DE.CM-01", "Networks and network services are monitored to find potentially adverse events", "monitoring",
     "monitoring", "critical",
     "Measures whether monitoring exists and is scraping live targets, rather than a dashboard nobody reads."),
    ("DE.CM-02", "The physical environment is monitored to find potentially adverse events", "monitoring", None,
     "low",
     "Not evidenced: no physical monitoring exists in a rented host."),
    ("DE.CM-03", "Personnel activity and technology usage are monitored to find potentially adverse events",
     "monitoring", 'audit_log', "medium",
     "Platform activity is recorded continuously in an append-only audit trail, with hundreds of new events a day, and the collector fails when the newest event is more than 30 days old, so monitoring is evidenced by a live trail rather than by a tool merely being installed."),
    ('DE.CM-06', 'External service provider activities and services are monitored to find potentially adverse events', 'monitoring', 'supplier_monitoring', 'medium', "Every critical and high supplier must have answered a probe in the last 26 hours and none may have failed one, measured from the probe history written daily by scripts/ops/supplier_health.py. Measured 30 Nov 2026: 9 suppliers probed, 0 down, latency recorded per provider. Stated limitation, and it is a real one: this measures reachability of one endpoint per provider, not the provider's full service health, so a status page can be green while a specific API is degraded; and a probe proves the provider answered, not what it did."),
    ("DE.CM-09", "Computing hardware and software, runtime environments, and their data are monitored to find "
     "potentially adverse events", "monitoring", "container_health", "high",
     "Every running container reporting healthy, or covered by the host watchdog, evidences runtime monitoring."),
]

_DE_AE = [
    ('DE.AE-02', 'Potentially adverse events are analyzed to better understand associated activities', 'incident', 'detection_analysis', 'high', "Every open correlation carries a written analysis naming the sources that observed the activity and citing the findings behind it, and every open incident has a completed analysis built from its own linked findings. This measures this platform's own detections, not a customer's."),
    ('DE.AE-03', 'Information is correlated from multiple sources', 'incident', 'siem_correlation', 'high', "Three correlation rules are recorded with what each detects, and they produce open correlations that span independent scanners over the findings register and the threat-intel advisories. The ten alert-stream rules need an event stream this host does not have, so they are not counted as correlation. This measures this platform's own sources."),
    ('DE.AE-04', 'The estimated impact and scope of adverse events are understood', 'incident', 'incident_analysis', 'high', 'chk_incident_analysis requires an impact summary on every incident and counts the ones without one. The incidents table carried no such column until 30 Nov 2026, so impact could not be evidenced at all. Stated limitation: impact states exposure rather than measured loss, because no incident has produced a measured loss.'),
    ('DE.AE-06', 'Information on adverse events is provided to authorized staff and tools', 'incident', 'incident_notification', 'medium', 'Measured as delivery to a named recipient: every incident notification must name a user, be tied to an incident and require acknowledgement, and the count acknowledged is recorded either way. Composing a message is not informing anybody.'),
    ('DE.AE-07', 'Cyber threat intelligence and other contextual information are integrated into the analysis', 'incident', 'threat_intel_joined', 'medium', "Intel is not merely received: each advisory is evaluated against the open findings, the matches are counted, and correlations cite the advisory they were joined to. This measures this platform's own estate and its own intel feeds."),
    ("DE.AE-08", "Incidents are declared when adverse events meet the defined incident criteria", "incident",
     "incident_register", "high",
     "Measures the incident register: whether incidents are recorded, contained and closed with times attached."),
]

_RS_MA = [
    ("RS.MA-01", "The incident response plan is executed in coordination with relevant third parties once an incident "
     "is declared", "incident", "incident_response_plan", "high",
     "A response plan is versioned in the repository and incidents are recorded, so the plan has somewhere to be "
     "exercised."),
    ("RS.MA-02", "Incident reports are triaged and validated", "incident", "incident_severity", "high",
     "Measures whether recorded events carry a severity from a fixed classification, which is the triage decision."),
    ("RS.MA-03", "Incidents are categorized and prioritized", "incident", 'incident_severity', "high",
     "Incidents carry a severity drawn from a fixed classification, and the collector reports not tested rather than passing when no incident has been classified at all."),
    ('RS.MA-04', 'Incidents are escalated or elevated as needed', 'incident', 'incident_escalation', 'high', "Every open critical or high incident must carry an escalation record naming the management body AND an acknowledgement-required notification to a named recipient, so 'escalated' cannot mean recorded and forgotten. Exercises are excluded, because paging the management body about a tabletop trains everyone to ignore the escalation."),
    ("RS.MA-05", "The criteria for initiating incident recovery are applied", "incident", 'dr_plan', "medium",
     "The plan names the conditions that initiate recovery: host unreachable and not recoverable in place, data corrupted or in doubt, the evidence store lost, or a scheduled rehearsal failing."),
]

_RS_AN = [
    ('RS.AN-03', 'Analysis is performed to establish what has taken place during an incident and the root cause of the incident', 'incident', 'incident_analysis', 'high', "chk_incident_analysis requires every incident to carry a root cause, and counts the ones that do not rather than accepting a narrative elsewhere. Records the platform derived carry analysis_source, so a derived root cause can never be mistaken for an analyst's conclusion. Stated limitation: derivation for a scan-derived incident states that no intrusion is evidenced; it is not an investigation."),
    ("RS.AN-06", "Actions performed during an investigation are recorded, and the records' integrity and provenance "
     "are preserved", "incident", 'investigation_recorded', "medium",
     "A recorded investigation states its hypothesis and findings, counts the actions taken and carries a completion time, with a written timeline behind it. Evidence is a recorded tabletop exercise: no production incident has occurred on this platform."),
    ('RS.AN-07', 'Incident data and metadata are collected, and their integrity and provenance are preserved', 'incident', 'incident_evidence_integrity', 'high', 'Every incident timeline entry and containment action carries a sha256 of its own content, recomputed by the collector from the same expression the writer used. A mismatch fails the control and is never re-hashed, because re-hashing would launder an edit made after the fact. Measured 30 Nov 2026: 5 timeline entries and 2 containment actions, all verifying.'),
    ('RS.AN-08', "An incident's magnitude is estimated and validated", 'incident', 'incident_analysis', 'medium', 'chk_incident_analysis requires a magnitude score on every incident and reports how many lack one. The score is anchored to severity with the derivation stated, so it is a recorded estimate rather than an assessment dressed up as measurement. Stated limitation: magnitude is severity-anchored and does not yet model data volume or customer impact.'),
]

_RS_CO = [
    ("RS.CO-02", "Internal and external stakeholders are notified of incidents", "incident", "incident_reporting",
     "critical",
     "Measures whether a regulatory notification procedure exists and has been exercised, not whether one is "
     "intended."),
    ('RS.CO-03', 'Information is shared with designated internal and external stakeholders', 'incident', 'stakeholder_notification', 'medium', 'The threat-notification register IS the stakeholder sharing log: who was told, when, over what channel, and whether the provider accepted it. The control fails if the log has never been written to or if any recorded notification carries no delivery proof. Measured 30 Nov 2026: 2 notifications recorded, both with provider message ids and named recipients. Stated limitation: the log proves delivery to the provider and names the recipients; it does not prove they read it, and it covers users of this platform only - not regulators, customers of customers, or any external stakeholder the owner has not designated.'),
]

_RS_MI = [
    ("RS.MI-01", "Incidents are contained", "incident", 'containment_recorded', "high",
     "Each containment action states why it was chosen, records whether it was executed, and requires verification afterwards. Evidence is a recorded tabletop exercise: no production incident has been contained."),
    ('RS.MI-02', 'Incidents are eradicated', 'incident', 'incident_eradication', 'high', 'chk_incident_eradication requires an eradication record before closure and fails a closed incident that has none. With no incident closed yet it reports not_tested rather than passing, because a control that passes on an empty set is a certificate.'),
]

_RC_RP = [
    ("RC.RP-01", "The recovery portion of the incident response plan is executed once initiated from the incident "
     "response process", "continuity", 'recovery_rehearsal', "high",
     "The off-host restore rehearsal is recorded with the dump it restored, the sha256 comparison and the number of table data entries recovered, so execution is evidenced by the drill's own record rather than by a claim."),
    ("RC.RP-02", "Recovery actions are selected, scoped, prioritized, and performed", "continuity", 'dr_plan', "medium",
     "The recovery plan states the restore order and why each step depends on the one before it, so recovery actions are selected and sequenced in advance instead of improvised during an outage."),
    ("RC.RP-03", "The integrity of backups and other restoration assets is verified before using them for restoration",
     "continuity", "backup_restore_tested", "critical",
     "The restore drill verifies the dump's sha256 before restoring, so integrity is checked before use rather than "
     "assumed."),
    ('RC.RP-04', 'Critical mission functions and cybersecurity risk management are considered to establish post-incident operational norms', 'continuity', 'post_incident_baseline', 'medium', 'chk_post_incident_baseline requires a post-incident state to be captured before an incident closes, and reports not_tested while no incident has closed rather than inferring a baseline from the fact that service resumed.'),
    ("RC.RP-05", "The integrity of restored assets is verified, systems and services are restored, and normal "
     "operating status is confirmed", "continuity", 'recovery_rehearsal', "high",
     "The rehearsal compares the restored dump's sha256 against the uploaded dump and records how many table data entries came back before the restore is accepted, so integrity is verified rather than assumed."),
    ("RC.RP-06", "The end of incident recovery is declared based on criteria, and incident-related documentation is "
     "completed", "continuity", 'dr_plan', "medium",
     "The plan defines the criteria for declaring recovery complete and requires the owner to declare it, so an answering platform is not mistaken for a recovered one."),
]

NIST_CSF = (
    _ID_AM + _ID_RA + _PR_AA + _PR_DS + _PR_PS + _PR_IR + _DE_CM + _DE_AE + _RS_MA + _RS_AN + _RS_CO + _RS_MI + _RC_RP
)

CATALOGUE = [("nist_csf", ref, title, cat, check, sev, basis) for ref, title, cat, check, sev, basis in NIST_CSF]

# Published structure, so a test can assert this file has not drifted from the framework.
FUNCTIONS = {"GV": 31, "ID": 21, "PR": 22, "DE": 11, "RS": 13, "RC": 8}
OFFICIAL_SUBCATEGORY_COUNT = sum(FUNCTIONS.values())  # 106
