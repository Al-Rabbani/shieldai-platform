-- m111: a risk register derived from live findings, with the evidence that produced each score.
--
-- WHY: nis2 Art.21.1.b asks for a risk register and the platform held none, so the control could only ever read
-- "not evidenced". A register typed by hand would be an opinion with a date on it, so the scores are derived from
-- the estate by scripts/ops/build_risk_register.py and every row carries the rationale that produced its likelihood
-- and impact. Likelihood comes from exploitation evidence (KEV, EPSS, CVSS) rather than severity, because severity
-- alone says how bad a defect would be, not whether anyone is using it.
--
-- treatment, treatment_plan and owner_email are written ONCE, on insert. A re-score must never overwrite a
-- management decision, so the builder's ON CONFLICT clause leaves those three columns alone.
CREATE TABLE IF NOT EXISTS risk_register (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    risk_ref text NOT NULL,
    title text NOT NULL,
    category text NOT NULL,
    source_type text NOT NULL,
    source_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    asset text,
    likelihood smallint NOT NULL CHECK (likelihood BETWEEN 1 AND 5),
    impact smallint NOT NULL CHECK (impact BETWEEN 1 AND 5),
    inherent_score smallint NOT NULL CHECK (inherent_score BETWEEN 1 AND 25),
    treatment text NOT NULL DEFAULT 'undecided'
        CHECK (treatment IN ('undecided', 'mitigate', 'accept', 'transfer', 'avoid')),
    treatment_plan text,
    owner_email text NOT NULL,
    rationale text NOT NULL,
    review_date date NOT NULL,
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'treating', 'accepted', 'closed')),
    finding_count integer NOT NULL DEFAULT 0,
    max_cvss numeric,
    epss_max numeric,
    kev_count integer NOT NULL DEFAULT 0,
    first_seen timestamptz NOT NULL DEFAULT now(),
    last_scored_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, risk_ref)
);

CREATE INDEX IF NOT EXISTS idx_risk_register_open ON risk_register (tenant_id, status, inherent_score DESC);
CREATE INDEX IF NOT EXISTS idx_risk_register_review ON risk_register (tenant_id, review_date);

ALTER TABLE risk_register ENABLE ROW LEVEL SECURITY;
ALTER TABLE risk_register FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS risk_register_tenant ON risk_register;
CREATE POLICY risk_register_tenant ON risk_register
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON risk_register TO gds;
