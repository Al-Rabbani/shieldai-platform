-- m124: AI risk tracked over time, and an evaluation record (NIST AI RMF MEASURE-3.1 and MEASURE-4.1).
--
-- Two things were missing and they are different things:
--
--   * ai_risk_register  — the AI risks themselves, DERIVED from what the platform can observe about its own AI
--                         systems (a model in live use that is not approved, a system with no privacy assessment,
--                         a system with no recorded human oversight, invocations that failed). Derived, so it cannot
--                         drift from the estate, and keyed on a hash so a re-run updates a risk instead of duplicating it.
--   * ai_risk_snapshots — the posture at a point in time, so "tracked over time" means a series and not one reading.
--                         Historical points are backfilled from compliance_assessment_history, which already holds
--                         real AI control verdicts per day; today's point comes from the live register. Nothing here
--                         is invented: every snapshot is a measurement that actually happened.
--   * ai_evaluations    — the recorded evaluation of those measurements, with findings and recommendations. An
--                         evaluation that found nothing is not an evaluation, and the collector fails on one.
--
-- Treatment is deliberately NOT decided here. The platform scores and describes the risk; choosing a treatment is
-- the owner's decision, exactly as with the estate risk register.

CREATE TABLE IF NOT EXISTS ai_risk_register (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL,
    risk_ref        text NOT NULL,
    system_key      text,
    risk_category   text NOT NULL,
    title           text NOT NULL,
    description     text NOT NULL,
    likelihood      integer NOT NULL CHECK (likelihood BETWEEN 1 AND 3),
    impact          integer NOT NULL CHECK (impact BETWEEN 1 AND 3),
    score           integer NOT NULL,
    treatment       text NOT NULL DEFAULT 'undecided',
    owner_email     text,
    first_seen      timestamptz NOT NULL DEFAULT now(),
    last_scored_at  timestamptz NOT NULL DEFAULT now(),
    closed_at       timestamptz,
    status          text NOT NULL DEFAULT 'open',
    evidence        jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, risk_ref)
);

CREATE TABLE IF NOT EXISTS ai_risk_snapshots (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    captured_at         timestamptz NOT NULL,
    source              text NOT NULL,
    controls_pass       integer NOT NULL,
    controls_not_tested integer NOT NULL,
    controls_total      integer NOT NULL,
    risks_total         integer,
    risks_by_band       jsonb NOT NULL DEFAULT '{}'::jsonb,
    avg_score           numeric,
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, captured_at, source)
);

CREATE TABLE IF NOT EXISTS ai_evaluations (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL,
    evaluated_at    timestamptz NOT NULL DEFAULT now(),
    systems_evaluated integer NOT NULL,
    risks_total     integer NOT NULL,
    highest_score   integer,
    findings        text NOT NULL,
    recommendations text NOT NULL,
    evaluator       text NOT NULL,
    evidence        jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now()
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['ai_risk_register', 'ai_risk_snapshots', 'ai_evaluations'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I', t || '_tenant', t);
        EXECUTE format(
            'CREATE POLICY %I ON %I FOR ALL USING '
            '(tenant_id = NULLIF(current_setting(''gds.tenant_id'', true), '''')::uuid) '
            'WITH CHECK (tenant_id = NULLIF(current_setting(''gds.tenant_id'', true), '''')::uuid)',
            t || '_tenant', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO gds', t);
    END LOOP;
END $$;

CREATE INDEX IF NOT EXISTS ai_risk_register_status_idx ON ai_risk_register (tenant_id, status, score DESC);
CREATE INDEX IF NOT EXISTS ai_risk_snapshots_captured_idx ON ai_risk_snapshots (tenant_id, captured_at);
CREATE INDEX IF NOT EXISTS ai_evaluations_evaluated_idx ON ai_evaluations (tenant_id, evaluated_at DESC);
