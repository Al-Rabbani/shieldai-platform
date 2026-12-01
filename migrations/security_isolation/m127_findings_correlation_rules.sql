-- m127: record the findings-correlation rule set as a rule set, in the platform's own rule table.
--
-- The first version of chk_siem_correlation counted DISTINCT rule_name FROM detection_correlations, which measures the
-- rules that HAPPENED TO FIRE. One of the three (same CVE reported by two independent scanners) currently matches
-- nothing, so the collector read "2 rules" and failed the control - correctly, but for the wrong reason: the rule set
-- is three rules, and a rule with no current match is still a rule that was applied and found nothing.
--
-- The set now lives in siem_correlation_rules alongside the ten alert-stream rules, distinguished by rule_type. That
-- is where a correlation rule belongs, and it makes the distinction visible: the ten alert rules need an event stream
-- this host does not have, while these three run over the findings register and the threat-intel advisories.
--
-- conditions records what each rule actually joins on, so the artefact states the rule rather than naming it.
-- origin is constrained to 'seeded' or 'tenant'; these are seeded, so they carry that value.

INSERT INTO siem_correlation_rules
    (id, tenant_id, name, rule_type, conditions, time_window_seconds, threshold, severity, is_active,
     fire_count, created_at, engineer_ids, team_names, origin, description)
SELECT gen_random_uuid(), t.tenant_id, v.name, 'findings_correlation', v.conditions::jsonb, v.window_s, v.threshold,
       v.severity, true, 0, now(), '[]'::jsonb, '[]'::jsonb, 'seeded', v.description
  FROM (SELECT DISTINCT tenant_id FROM security_findings) t
 CROSS JOIN (VALUES
    ('FIND-MULTI-SCANNER',
     '{"join":"security_findings.cve","where":"status=open","group_by":"cve","having":"count(distinct scanner) >= 2"}',
     86400, 2, 'high',
     'The same CVE reported independently by more than one scanner. Independent corroboration separates a real defect from one tool false positive.'),
    ('FIND-INTEL-MATCHED',
     '{"join":"security_findings.cve = threat_intel_advisories.cve_id","where":"status=open","escalate":"kev_listed -> critical"}',
     604800, 1, 'critical',
     'A CVE in this estate that also appears in a threat-intel advisory. A KEV-listed advisory escalates to critical because exploitation is observed in the wild.'),
    ('FIND-ASSET-MULTI-SCANNER',
     '{"join":"security_findings.target","where":"status=open","group_by":"target","having":"count(distinct scanner) >= 3"}',
     86400, 3, 'medium',
     'One asset examined by three or more independent scanners, which is where single-tool blind spots are widest.')
 ) AS v(name, conditions, window_s, threshold, severity, description)
 WHERE NOT EXISTS (
    SELECT 1 FROM siem_correlation_rules r
     WHERE r.tenant_id = t.tenant_id AND r.name = v.name AND r.rule_type = 'findings_correlation');
