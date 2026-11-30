-- m121_legal_obligations: the register of legal obligations applying to this platform and its AI systems.
--
-- GOVERN-1.1 asked for a register of the legal obligations applying to the AI system and the platform held none, so the
-- obligation could not be evidenced at all. The rows below are the obligations this platform is ACTUALLY subject to,
-- each mapped to the control that evidences it, so an obligation with no control behind it is visible as a gap rather
-- than assumed covered. NIST AI RMF is deliberately NOT listed: it is a voluntary framework, not law.
--
-- The tenant is derived from the rows that already exist rather than hardcoded, which is how every other seed in this
-- repository is written: the migrate runner does not expand psql variables.

CREATE TABLE IF NOT EXISTS legal_obligations (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL,
    obligation_ref   text NOT NULL,
    regulation       text NOT NULL,
    article          text NOT NULL,
    jurisdiction     text NOT NULL,
    title            text NOT NULL,
    obligation_text  text NOT NULL,
    applies_to       text NOT NULL CHECK (applies_to IN ('platform', 'ai_system', 'both')),
    control_ref      text,
    control_framework text,
    owner_email      text,
    review_date      date,
    status           text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'not_applicable', 'superseded')),
    notes            text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT legal_obligations_unique UNIQUE (tenant_id, regulation, article)
);

CREATE INDEX IF NOT EXISTS ix_legal_obligations_status ON legal_obligations (status, review_date);

ALTER TABLE legal_obligations ENABLE ROW LEVEL SECURITY;
ALTER TABLE legal_obligations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS legal_obligations_tenant ON legal_obligations;
CREATE POLICY legal_obligations_tenant ON legal_obligations
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON legal_obligations TO gds;

INSERT INTO legal_obligations
    (id, tenant_id, obligation_ref, regulation, article, jurisdiction, title, obligation_text, applies_to,
     control_framework, control_ref, owner_email, review_date, notes)
SELECT gen_random_uuid(), t.tenant_id, v.obligation_ref, v.regulation, v.article, v.jurisdiction, v.title,
       v.obligation_text, v.applies_to, v.control_framework, v.control_ref, v.owner_email, v.review_date, v.notes
  FROM (SELECT DISTINCT tenant_id FROM ai_models WHERE is_active) t
  CROSS JOIN (VALUES
    ('LO-NIS2-21', 'NIS2', 'Art.21', 'EU', 'Cyber risk-management measures',
     'Take appropriate and proportionate technical, operational and organisational measures to manage the risks posed to network and information systems, including the ten measures in Art.21(2).',
     'platform', 'nis2', 'Art.21.2.a.1', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'Evidenced by the NIS2 Art.21.2 family, each with its own control row.'),
    ('LO-NIS2-23', 'NIS2', 'Art.23', 'EU', 'Reporting obligations',
     'Notify the CSIRT or competent authority of a significant incident without undue delay, within 24 hours for an early warning, 72 hours for a notification and one month for a final report.',
     'platform', 'nis2', 'Art.21.2.b.6', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'The 24 and 72 hour windows are measured by the incident notification controls.'),
    ('LO-DORA-6', 'DORA', 'Art.6', 'EU', 'ICT risk management framework',
     'Have a sound, comprehensive and well-documented ICT risk management framework as part of the overall risk management system.',
     'platform', 'dora', 'Art.6', 'president@globaldigitalstreams.com', DATE '2027-05-30', NULL),
    ('LO-DORA-9', 'DORA', 'Art.9', 'EU', 'Protection and prevention',
     'Monitor and control the security and functioning of ICT systems, and put in place adequate protection and prevention measures.',
     'platform', 'dora', 'Art.9(2)', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'Measured as a composite of five already-measured protections.'),
    ('LO-DORA-11', 'DORA', 'Art.11', 'EU', 'Business continuity and recovery',
     'Have in place an ICT business continuity policy and plans, tested at least annually.',
     'platform', 'dora', 'Art.11', 'president@globaldigitalstreams.com', DATE '2027-05-30', NULL),
    ('LO-GDPR-5', 'GDPR', 'Art.5', 'EU', 'Principles of processing',
     'Process personal data lawfully, fairly and transparently, for specified purposes, limited to what is necessary, accurate, kept no longer than necessary, and securely.',
     'both', 'iso27001', '8.10', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'Storage limitation is the retention schedule, enforced nightly.'),
    ('LO-GDPR-28', 'GDPR', 'Art.28', 'EU', 'Processor obligations',
     'Use only processors providing sufficient guarantees, under a written contract, and remain responsible for their compliance.',
     'platform', 'nis2', 'Art.21.2.d.1', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'Evidenced by the supplier register and its security-terms controls.'),
    ('LO-GDPR-32', 'GDPR', 'Art.32', 'EU', 'Security of processing',
     'Implement appropriate technical and organisational measures to ensure a level of security appropriate to the risk, including encryption and ongoing confidentiality.',
     'both', 'iso27001', '8.24', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'Encryption at rest is measured, not asserted.'),
    ('LO-GDPR-33', 'GDPR', 'Art.33', 'EU', 'Notification of a personal data breach',
     'Notify the supervisory authority without undue delay and, where feasible, not later than 72 hours after becoming aware of a personal data breach.',
     'platform', 'nis2', 'Art.21.2.b.6', 'president@globaldigitalstreams.com', DATE '2027-05-30', NULL),
    ('LO-GDPR-35', 'GDPR', 'Art.35', 'EU', 'Data protection impact assessment',
     'Carry out a DPIA before processing likely to result in a high risk to the rights and freedoms of natural persons, in particular new technologies.',
     'ai_system', 'nist_ai_rmf', 'MEASURE-2.10', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'An AI system processing personal data is the classic Art.35(3) case; mapped to the AI privacy assessment, which is not yet complete and says so.'),
    ('LO-AIACT-9', 'EU AI Act', 'Art.9', 'EU', 'Risk management system',
     'Put in place, implement, document and maintain a risk management system for high-risk AI systems, as a continuous iterative process.',
     'ai_system', 'nist_ai_rmf', 'MANAGE-1.1', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'Applies where a system is classified high-risk; the classification itself is recorded per system.'),
    ('LO-AIACT-13', 'EU AI Act', 'Art.13', 'EU', 'Transparency and instructions for use',
     'High-risk AI systems shall be designed and developed so that their operation is sufficiently transparent to enable deployers to interpret and use the output appropriately.',
     'ai_system', 'nist_ai_rmf', 'MAP-1.1', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'The intended-purpose statement per system is the deployer-facing record.'),
    ('LO-AIACT-14', 'EU AI Act', 'Art.14', 'EU', 'Human oversight',
     'High-risk AI systems shall be designed so that they can be effectively overseen by natural persons, including the ability to intervene or stop the system.',
     'ai_system', 'nist_ai_rmf', 'GOVERN-2.1', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'The accountable owner per system is the named human who can intervene.'),
    ('LO-AIACT-50', 'EU AI Act', 'Art.50', 'EU', 'Transparency obligations for certain AI systems',
     'Inform natural persons that they are interacting with an AI system, unless obvious from the circumstances.',
     'ai_system', 'nist_ai_rmf', 'GOVERN-2.1', 'president@globaldigitalstreams.com', DATE '2027-05-30',
     'The Co-Pilot interface states that it is an AI agent.')
  ) AS v(obligation_ref, regulation, article, jurisdiction, title, obligation_text, applies_to,
         control_framework, control_ref, owner_email, review_date, notes)
ON CONFLICT (tenant_id, regulation, article) DO NOTHING;
