-- m151: the posture-drop alert, with the history it needs to mean anything.
--
-- WHY. components/settings/PostureDropAlertCard.jsx reads and writes PostureAlertConfig - is_enabled,
-- threshold_score, max_drop_points, a Slack channel - and that entity had no table, so the card saved
-- nothing and read nothing. The card is not the whole gap though: the platform had no posture HISTORY at
-- all. executive_risk_api.score_from_counts() computes the score live from open findings on every request
-- and stores nothing, so "the score dropped by 5 points" was not a fact any query could establish. A config
-- table on its own would be a threshold over a measurement that does not exist - the dead control this
-- session keeps finding - which is why the history lands in the same migration.
--
-- This also unblocks a refusal recorded earlier: A1 shipped only three measurable conditions because
-- "risk-score-drop was REFUSED: no risk-history table exists" (docs/decisions, autonomy/conditions.py).
-- posture_score_snapshots is that table.
--
-- ONE CONFIG ROW PER TENANT, enforced by the unique constraint rather than by the UI reading "the first
-- row": two rows would make "the threshold" ambiguous and the reader picks one silently.
--
-- ONE SNAPSHOT PER TENANT PER DAY, so a re-run of the capture updates that day instead of appending a
-- second reading of the same moment. captured_on is a date column rather than an expression index on
-- captured_at, because an ON CONFLICT needs a real constraint to name.
CREATE TABLE IF NOT EXISTS posture_alert_config (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    is_enabled          boolean NOT NULL DEFAULT true,
    threshold_score     numeric(5,1) NOT NULL DEFAULT 75,
    max_drop_points     numeric(5,1) NOT NULL DEFAULT 5,
    slack_channel_id    text,
    slack_channel_name  text,
    updated_by          text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT posture_alert_config_one_per_tenant UNIQUE (tenant_id),
    -- A score is 0..100. A threshold outside it would either always fire or never fire, and both read as a
    -- working alert until someone needs it.
    CONSTRAINT posture_alert_config_threshold_range CHECK (threshold_score >= 0 AND threshold_score <= 100),
    CONSTRAINT posture_alert_config_drop_range CHECK (max_drop_points > 0 AND max_drop_points <= 100)
);

CREATE TABLE IF NOT EXISTS posture_score_snapshots (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL,
    captured_on     date NOT NULL,
    captured_at     timestamptz NOT NULL DEFAULT now(),
    overall_score   numeric(5,1) NOT NULL,
    grade           text,
    trend           text,
    counts          jsonb NOT NULL DEFAULT '{}'::jsonb,
    -- Which scorer produced it. A snapshot whose scoring policy is unknown cannot be compared with one
    -- taken under a different policy without saying so.
    scorer          text NOT NULL,
    CONSTRAINT posture_score_snapshots_one_per_day UNIQUE (tenant_id, captured_on),
    CONSTRAINT posture_score_snapshots_range CHECK (overall_score >= 0 AND overall_score <= 100)
);

CREATE INDEX IF NOT EXISTS idx_posture_snapshots_recent
    ON posture_score_snapshots (tenant_id, captured_on DESC);

ALTER TABLE posture_alert_config ENABLE ROW LEVEL SECURITY;
ALTER TABLE posture_alert_config FORCE ROW LEVEL SECURITY;
ALTER TABLE posture_score_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE posture_score_snapshots FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS posture_alert_config_tenant ON posture_alert_config;
CREATE POLICY posture_alert_config_tenant ON posture_alert_config FOR ALL
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS posture_score_snapshots_tenant ON posture_score_snapshots;
CREATE POLICY posture_score_snapshots_tenant ON posture_score_snapshots FOR ALL
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

COMMENT ON TABLE posture_alert_config IS
    'The posture-drop alert settings the settings card writes. One row per tenant, enforced by a unique '
    'constraint so "the threshold" is never ambiguous.';
COMMENT ON TABLE posture_score_snapshots IS
    'One posture score per tenant per day, computed by the same score_from_counts() the dashboard reads. '
    'This is the history a "the score dropped" claim needs; before it, the score existed only per request.';
