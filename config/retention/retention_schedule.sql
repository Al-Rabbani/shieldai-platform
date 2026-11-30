-- The declared retention schedule. Every window carries the reason it is that number, and every rule says whether the
-- authorisation behind it is the platform's own default or a management decision.
--
-- These are PLATFORM DEFAULTS: they are enforced and measured, and approval_status records honestly that the
-- management body has not signed the schedule. docs/security/data-retention-policy.md states the same, so the
-- document and the rows cannot drift apart.
INSERT INTO retention_rules (tenant_id, table_name, time_column, retention_days, data_class, rationale, legal_basis, authorised_by, approval_status, approved_at)
VALUES
 (:'tenant'::uuid, 'user_sessions', 'expires_at', 30, 'personal',
  'A session row past its expiry grants nothing but still holds a session identifier and the address it came from, so keeping it only lengthens the window in which a dead credential exists. Thirty days past expiry is long enough to investigate a recent login complaint.',
  'Data minimisation: personal data kept no longer than needed for the purpose it was collected for.',
  'platform default schedule v1.0 (docs/security/data-retention-policy.md)', 'platform_default', now()),
 (:'tenant'::uuid, 'notifications', 'created_at', 365, 'operational',
  'Operational messages to the operator. An open notification is closed by its subject being resolved, so once it is a year old it has no remaining operational value and its retention is a liability rather than a record.',
  NULL,
  'platform default schedule v1.0 (docs/security/data-retention-policy.md)', 'platform_default', now()),
 (:'tenant'::uuid, 'supplier_health_probes', 'checked_at', 180, 'operational',
  'Daily reachability probes of nine providers. Half a year of history is enough to show a trend or answer "was it down when", and the table otherwise grows without limit.',
  NULL,
  'platform default schedule v1.0 (docs/security/data-retention-policy.md)', 'platform_default', now()),
 (:'tenant'::uuid, 'threat_intel_advisories', 'fetched_at', 365, 'intel',
  'Advisory snapshots refetched from the upstream feeds. A year covers an annual audit cycle; anything older is superseded by a fresh copy of the same advisory.',
  NULL,
  'platform default schedule v1.0 (docs/security/data-retention-policy.md)', 'platform_default', now()),
 (:'tenant'::uuid, 'compliance_assessment_history', 'assessed_at', 400, 'evidence',
  'Assessment trend history. 400 days keeps a full year plus the comparison window, which is what a review of "did this control regress" needs, and no more.',
  'Evidence retention for the audit cycle it supports.',
  'platform default schedule v1.0 (docs/security/data-retention-policy.md)', 'platform_default', now()),
 (:'tenant'::uuid, 'cloud_finding_status_history', 'created_at', 730, 'evidence',
  'Status transitions of cloud findings. Two years allows a before-and-after view across two annual audits; the finding itself is kept, only its transition log expires.',
  'Evidence retention for the audit cycle it supports.',
  'platform default schedule v1.0 (docs/security/data-retention-policy.md)', 'platform_default', now()),
 (:'tenant'::uuid, 'audit_events', 'created_at', 1095, 'evidence',
  'The audit trail is evidence of processing and is the LAST thing that may be deleted, so its window is measured in years and nothing has reached it. It is declared rather than exempted, because an exempt table is an unmeasured promise.',
  'Record-keeping expectations under NIS2 Art.21 and DORA Art.9: three years is the floor, not a target.',
  'platform default schedule v1.0 (docs/security/data-retention-policy.md)', 'platform_default', now())
ON CONFLICT (tenant_id, table_name, time_column) DO NOTHING;
