-- m126: detection correlations over the platform's real multi-source data.
--
-- WHY THIS TABLE EXISTS AND IS NOT siem_correlated_incidents.
-- The platform already holds ten SIEM correlation rules (Brute Force, C2 Beaconing, Impossible Travel, Port Scan...)
-- and every one of them needs alert_events. alert_events holds ZERO rows: there is no alert stream on this host, so
-- those ten rules can never fire and correlation has never produced a single artefact. Wiring them to an empty table
-- would be a rule set that reads as detection and detects nothing.
--
-- What DOES exist is real and multi-source: 579 open findings from eight scanners (trivy, nuclei, nmap, httpx,
-- semgrep, ffuf, gobuster, manual) and 1,816 threat-intel advisories. Correlating those is genuine correlation across
-- independent sources, and it is what this table holds. It is deliberately separate from siem_correlated_incidents so
-- nobody can read a findings correlation as an alert-stream incident.
--
-- correlation_ref is deterministic (COR-<hash of rule + match key>), so a re-run updates a correlation instead of
-- duplicating it, and a correlation whose findings are all closed is resolved rather than deleted - the history of
-- what was once correlated survives.

CREATE TABLE IF NOT EXISTS detection_correlations (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid NOT NULL,
    correlation_ref   text NOT NULL,
    rule_name         text NOT NULL,
    rule_basis        text NOT NULL,
    severity          text NOT NULL,
    match_key         text NOT NULL,
    finding_ids       jsonb NOT NULL DEFAULT '[]'::jsonb,
    finding_count     integer NOT NULL DEFAULT 0,
    distinct_scanners integer NOT NULL DEFAULT 0,
    scanner_names     text[] NOT NULL DEFAULT '{}',
    intel_refs        jsonb NOT NULL DEFAULT '[]'::jsonb,
    summary           text NOT NULL,
    mitre_technique   text,
    status            text NOT NULL DEFAULT 'open',
    first_seen        timestamptz NOT NULL DEFAULT now(),
    last_seen         timestamptz NOT NULL DEFAULT now(),
    resolved_at       timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS detection_correlations_ref_uniq
    ON detection_correlations (tenant_id, correlation_ref);

CREATE INDEX IF NOT EXISTS detection_correlations_open_idx
    ON detection_correlations (tenant_id, status, severity);

ALTER TABLE detection_correlations ENABLE ROW LEVEL SECURITY;
ALTER TABLE detection_correlations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS detection_correlations_tenant ON detection_correlations;
CREATE POLICY detection_correlations_tenant ON detection_correlations
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON detection_correlations TO gds;

-- A correlation must say something. A row with an empty summary is a label, not an analysis.
ALTER TABLE detection_correlations
    DROP CONSTRAINT IF EXISTS detection_correlations_summary_substantive;
ALTER TABLE detection_correlations
    ADD CONSTRAINT detection_correlations_summary_substantive
    CHECK (length(btrim(summary)) >= 120);

-- A rule set is an artefact. This records the three rules this platform actually runs, with what each detects, so
-- DE.AE-03 has a rule set in writing rather than an inference from code.
COMMENT ON TABLE detection_correlations IS
'Findings correlation across independent scanners and threat intel. Rules: (1) FIND-MULTI-SCANNER - the same CVE '
'reported by two or more independent scanners; (2) FIND-KEV-EXPOSED - a CVE present in this estate that appears in '
'the CISA KEV catalogue, i.e. known to be exploited in the wild; (3) FIND-ASSET-MULTI-SCANNER - one asset under the '
'lens of three or more scanners, which is where single-tool blind spots are widest.';
