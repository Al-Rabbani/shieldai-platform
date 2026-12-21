-- m152: the Slack alert filter, and the delivery path that reads it.
--
-- WHY. components/settings/SlackAlertSettingsCard.jsx reads and writes SlackAlertSetting - is_enabled,
-- min_severity, notify_findings, notify_incidents, notify_risk_limits - and that entity had no table, so
-- the card showed its defaults and saved nothing while telling the operator "new alerts use it
-- immediately". Nothing read a filter either: alerts/engine.fire_alert and check_alerts.py delivered to
-- every configured channel regardless of severity. So the card's promise was false twice over.
--
-- THE FILTER IS ONLY REAL IF DELIVERY CONSULTS IT, which is why apps/api/gds_api/alerts/slack_gate.py
-- lands with this table and is called from fire_alert, check_alerts.py and the posture capture.
--
-- NO WEBHOOK URL IS STORED HERE. The card does not send one, and a webhook URL is a credential that can
-- post into a customer's workspace: it stays in the environment (SLACK_WEBHOOK_URL) where it already is,
-- not in a tenant table that any user with findings:read could select.
--
-- ONE ROW PER TENANT, enforced by the constraint rather than by the UI reading "the first row": two rows
-- would make "the filter" ambiguous and the dispatcher would pick one silently.
CREATE TABLE IF NOT EXISTS slack_alert_settings (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    is_enabled          boolean NOT NULL DEFAULT true,
    min_severity        text NOT NULL DEFAULT 'high',
    notify_findings     boolean NOT NULL DEFAULT true,
    notify_incidents    boolean NOT NULL DEFAULT true,
    notify_risk_limits  boolean NOT NULL DEFAULT true,
    updated_by          text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT slack_alert_settings_one_per_tenant UNIQUE (tenant_id),
    -- The card offers exactly these four. A fifth value would be a severity the gate cannot rank, and a
    -- filter that cannot rank its own threshold either drops everything or nothing.
    CONSTRAINT slack_alert_settings_severity
        CHECK (min_severity IN ('critical', 'high', 'medium', 'low'))
);

ALTER TABLE slack_alert_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE slack_alert_settings FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS slack_alert_settings_tenant ON slack_alert_settings;
CREATE POLICY slack_alert_settings_tenant ON slack_alert_settings FOR ALL
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

COMMENT ON TABLE slack_alert_settings IS
    'The Slack alert filter the settings card writes: minimum severity and which alert categories reach the '
    'channel. Read by alerts/slack_gate.py before delivery. One row per tenant, enforced by a unique '
    'constraint. No webhook URL: that credential stays in the environment.';
COMMENT ON COLUMN slack_alert_settings.min_severity IS
    'Lowest severity that reaches Slack. critical = critical only; low = every severity.';
