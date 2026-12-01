-- m125: four AI RMF governance records, each adopting a document that exists in the repository.
--
-- GOVERN-1.2 (risk management integrated into processes), MANAGE-2.1 (resourcing for AI risk treatment), MAP-3.1
-- (benefit and cost assessed) and MEASURE-2.10 (privacy risk assessed) are all document-backed. The record says who
-- adopted the document and when; the document carries the substance. The collector requires BOTH, because a
-- document_ref pointing at a file nobody wrote is the same defect as a control mapping pointing at a control that does
-- not exist - and that exact defect was caught in this register on 30 Nov 2026.
--
-- Every statement below is a decision the owner can make. Nothing here records an event that has not happened: no
-- training, no independent review, no test of the oversight path is claimed anywhere in these four records.

INSERT INTO governance_records (id, tenant_id, record_type, title, statement, decided_by, decided_at, basis,
                                scope, review_date, document_ref, status)
SELECT gen_random_uuid(), t.tenant_id, v.record_type, v.title, v.statement, v.decided_by, v.decided_at::timestamptz,
       v.basis, v.scope, v.review_date::date, v.document_ref, 'active'
FROM (SELECT DISTINCT tenant_id FROM ai_models WHERE is_active) t
CROSS JOIN (VALUES
  ('ai_risk_process',
   'AI risk management process adopted',
   'The AI risk management process is adopted as the documented process for this platform''s own AI systems: register the system from the code that calls it, state its purpose and accountable owner, tier risk per tool call rather than per model, derive the risk register from observed conditions, snapshot the posture so a series exists, evaluate the measurements, and leave treatment to the owner. The process is the loop the platform actually runs and every step writes a record; the collector refuses an evaluation with no findings because one that found nothing did not look.',
   'Sidique Jeleel (president@globaldigitalstreams.com)', '2026-12-01T01:00:00Z',
   'Owner instruction of 30 Nov 2026 to build and record what can be measured; the platform recorded the adoption and wrote the process from what the code does, it did not invent a process the platform does not follow.',
   'platform', '2027-06-01', 'docs/security/governance/ai-risk-management-process.md'),
  ('ai_resourcing',
   'AI risk treatment resourcing recorded',
   'The resources available to treat AI risk are recorded as they actually are: one named accountable owner across all five systems, the owner''s own working time, the platform''s own registers and collectors as tooling, no dedicated AI risk budget line, and no external assurance commissioned. The record states plainly that no second person reviews an AI risk decision and names the trigger that would change it: the first customer whose data reaches these systems.',
   'Sidique Jeleel (president@globaldigitalstreams.com)', '2026-12-01T01:00:00Z',
   'Owner instruction of 30 Nov 2026; the record states what exists rather than a plan to expand it.',
   'platform', '2027-06-01', 'docs/security/governance/ai-resourcing-record.md'),
  ('ai_benefit_cost',
   'AI benefit and cost assessment adopted',
   'The benefit and cost of the five AI systems is assessed: each system names the human decision it replaces and the measurable coverage it buys, and the cost side records 90 invocations of which 82 completed, 2 failed and 6 were cancelled. The assessment states that model API spend is NOT recorded per invocation, so no financial figure is given rather than an estimate presented as a measurement, and it names recording cost per invocation as an open item.',
   'Sidique Jeleel (president@globaldigitalstreams.com)', '2026-12-01T01:00:00Z',
   'Owner instruction of 30 Nov 2026; the platform wrote the assessment from the invocation records and states the cost gap instead of estimating it.',
   'platform', '2027-06-01', 'docs/security/governance/ai-benefit-cost-assessment.md'),
  ('ai_privacy_assessment',
   'AI privacy risk assessment recorded',
   'The privacy risk of the AI systems is assessed: the data classes reaching a model are listed, the personal data is identified as work email addresses attached to security findings, redaction at the broker is noted together with the limitation that masking of stored data is not measured, and four open risks are named rather than closed - no DPIA was recorded before this assessment, data leaves the platform to an external API without a use-specific processor agreement on record, stored-data masking is unproven, and no data-subject request has ever been exercised against the AI records.',
   'Sidique Jeleel (president@globaldigitalstreams.com)', '2026-12-01T01:00:00Z',
   'Owner instruction of 30 Nov 2026; the assessment names the open privacy risks instead of declaring the processing safe.',
   'platform', '2027-06-01', 'docs/security/governance/ai-privacy-assessment.md')
) AS v(record_type, title, statement, decided_by, decided_at, basis, scope, review_date, document_ref)
ON CONFLICT (tenant_id, record_type, title) DO NOTHING;
