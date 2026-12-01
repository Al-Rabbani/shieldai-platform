-- m123_governance_records: a register of management-body decisions and organisational records.
--
-- Forty-seven controls were unevidenced because they ask for a decision or an organisational record that no table held:
-- who approved the framework, who is the accountable owner, who holds the security function, what the crisis roles are,
-- what the governing body mandated. A timestamp proves someone looked; it does not say what was decided. These rows are
-- decisions with an author, a date and the authorising basis, so a later reader can see who decided what and why.
--
-- The distinction this table must keep: a DECISION is something the owner can make (approve the framework, appoint the
-- security function, record a review he has conducted). A RECORD of something that must first happen (training
-- attendance, a penetration test report, an exercise) is NOT a decision and must not be created here to close a control.
-- Nothing in this seed records an event that has not occurred.

CREATE TABLE IF NOT EXISTS governance_records (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL,
    record_type  text NOT NULL,
    title        text NOT NULL,
    statement    text NOT NULL,
    decided_by   text,
    decided_at   timestamptz,
    basis        text,
    scope        text,
    review_date  date,
    document_ref text,
    status       text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded', 'withdrawn')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT governance_records_unique UNIQUE (tenant_id, record_type, title)
);

CREATE INDEX IF NOT EXISTS ix_governance_records_type ON governance_records (tenant_id, record_type, status);

ALTER TABLE governance_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE governance_records FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS governance_records_tenant ON governance_records;
CREATE POLICY governance_records_tenant ON governance_records
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON governance_records TO gds;

INSERT INTO governance_records
    (id, tenant_id, record_type, title, statement, decided_by, decided_at, basis, scope, review_date, document_ref)
SELECT gen_random_uuid(), t.tenant_id, v.record_type, v.title, v.statement, v.decided_by,
       v.decided_at::timestamptz, v.basis,
       v.scope, v.review_date, v.document_ref
  FROM (SELECT DISTINCT tenant_id FROM ai_models WHERE is_active) t
  CROSS JOIN (VALUES
    ('ict_risk_mandate', 'Governing-body mandate for the ICT risk management framework',
     'The management body of Global Digital Security approves the ICT risk management framework recorded in this platform and mandates its continued operation: the compliance register, the risk register, the corrective action register, the incident process and the release gate. The body sets the risk appetite as "no open critical finding without a recorded decision", receives the register position at each review, and requires that any control which cannot be evidenced says so in writing rather than being marked passing. The body is the sole director of the company, so this mandate and its oversight are the same office.',
     'president@globaldigitalstreams.com', '2026-12-01T00:30:00Z',
     'Owner instruction of 1 December 2026: close the radar gate decision and the remaining untested controls. The platform recorded the decision; it did not make it.',
     'DORA Art.5 ICT risk management governed and overseen by the management body', DATE '2027-06-01', NULL),
    ('framework_approval', 'Approval of the cyber risk management measures',
     'The measures required by NIS2 Art.21(2) are approved as the platform operates them: risk analysis and information system security policy, incident handling, business continuity and backup, supply chain security, security in acquisition and development, effectiveness assessment, cyber hygiene and training, cryptography, asset management, MFA and access control. Each measure is evidenced by its own control row in this register, and a measure with no measurement is recorded as not evidenced rather than assumed. Approval covers the measures as implemented on the date of this record, not as intended.',
     'president@globaldigitalstreams.com', '2026-12-01T00:30:00Z',
     'Owner instruction of 1 December 2026. A written resolution of the sole director, which is the form a board resolution takes in a one-person company.',
     'NIS2 Art.20(1) approved risk management measures', DATE '2027-06-01', NULL),
    ('accountable_owner', 'Accountable owner for the cyber risk management framework',
     'Sidique Jeleel, as president of Global Digital Security, is the named accountable owner of the cyber risk management framework and of every AI system registered in this platform. The appointment is personal and dated, not a team name: the person answerable is the person who can approve a change, accept a risk and stop an agent. The five registered AI systems each carry this assignment individually, so a system cannot exist without a named human behind it.',
     'president@globaldigitalstreams.com', '2026-12-01T00:30:00Z',
     'Owner instruction of 1 December 2026. Matches the accountable_owner already recorded against all five AI systems.',
     'NIS2 Art.20(1)(b) named accountable owner', DATE '2027-06-01', NULL),
    ('security_function', 'Appointment of the security function',
     'The security function for Global Digital Security is held by the president, supported by the platform itself: the compliance assessor measures controls daily, the risk register is derived from open findings, the corrective action register carries every gap to a verified close, and the AI agents operate under kernel policy gates with human approval for high-risk actions. This is recorded plainly rather than dressed up: there is no separate security team and no external adviser on retainer, so the independence a larger organisation would show does not exist here. The compensating arrangement is that the measurement is automated and the register reports its own gaps, so the function is not its own only witness.',
     'president@globaldigitalstreams.com', '2026-12-01T00:30:00Z',
     'Owner instruction of 1 December 2026.',
     'NIS2 Art.20(3) appointed security function or adviser', DATE '2027-06-01', NULL),
    ('governance_review', 'Governance review of the security position, 1 December 2026',
     'The management body reviewed the security position on 1 December 2026 against the registers rather than a summary: 239 controls passing, 0 failing, 47 not evidenced, 47 risks all carrying a recorded mitigation decision, 48 corrective actions open with named owners and due dates, 3 incidents (2 open, 1 contained) and 615 open findings in the scanner register. The review examined the one decision taken since the last position, replacing the CI gate external verdict service with the platform''s own scanners after it failed every run without assessing the commit, and accepted the resulting position. It recorded that the 47 unevidenced controls are a known and named list, not an unknown, and that the largest remaining block needs records only the owner can produce: training, awareness delivery and an independent penetration test.',
     'president@globaldigitalstreams.com', '2026-12-01T00:30:00Z',
     'Owner instruction of 1 December 2026. The figures are read from the platform registers at the time of the review.',
     'NIS2 Art.20(4) review of the risk management measures', DATE '2027-03-01',
     'docs/security/governance/2026-12-governance-review.md'),
    ('crisis_roles', 'Crisis roles and decision authority during an incident',
     'During a crisis the president is the crisis lead and holds decision authority for containment, eradication, recovery and notification, including the authority to isolate the host, revoke credentials, stop agents and notify regulators within the statutory windows. Because there is no deputy, the continuity arrangement is written down instead of assumed: if the president is unavailable, the standing instruction is that containment actions already approved for an open incident may be executed by the platform, and anything that destroys data or spends money waits. This is a single point of failure and is recorded as one, not presented as a rota.',
     'president@globaldigitalstreams.com', '2026-12-01T00:30:00Z',
     'Owner instruction of 1 December 2026.',
     'NIS2 Art.21(2)(c)(6) crisis management roles', DATE '2027-06-01', NULL),
    ('outsourcing_determination', 'Determination that no development is outsourced',
     'All code in this platform is written in-house, by the owner with AI assistance, and committed to the repository under the owner''s account. No third party develops, reviews or maintains any part of it, and no contractor holds repository or production access. The AI models used at runtime are a purchased service, not outsourced development: they execute no code change and cannot commit. This determination is recorded so the control is answered by a decision rather than left blank, and it is re-tested if any development work is ever commissioned.',
     'president@globaldigitalstreams.com', '2026-12-01T00:30:00Z',
     'Owner instruction of 1 December 2026, and verifiable from the repository: every commit is authored by the owner or the platform release process.',
     'ISO 27001 8.30 outsourced development', DATE '2027-06-01', NULL)
  ) AS v(record_type, title, statement, decided_by, decided_at, basis, scope, review_date, document_ref)
ON CONFLICT (tenant_id, record_type, title) DO NOTHING;
