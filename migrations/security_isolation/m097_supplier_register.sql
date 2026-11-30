-- m097: the supplier and service-provider register.
--
-- WHY: nine controls (nis2 Art.21.2.d.1/d.2/d.3/d.5/d.6, nist_csf ID.AM-04/ID.RA-10, nist_ai_rmf GOVERN-6.1/
-- MANAGE-3.1) had no collector because the platform held no supplier record at all. A control cannot be
-- evidenced from a table that does not exist, and inventing a verdict for one is the exact inflation this
-- assessment exists to prevent. The register records what is true per supplier, including the gaps.
--
-- The columns are the questions the controls actually ask: is there an inventory (services_supplied), is each
-- supplier risk-classified (risk_tier + rationale), do agreements carry security requirements
-- (security_requirements_in_agreement + security_terms_ref), is supplier access reviewed (access_to_systems +
-- access_reviewed_at), and has concentration been assessed (concentration_note + concentration_assessed_at).
-- A false or null here is a measured gap, not an absence of data.

CREATE TABLE IF NOT EXISTS suppliers (
    id                                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                         uuid NOT NULL,
    name                              text NOT NULL,
    category                          text NOT NULL,
    services_supplied                 text NOT NULL,
    data_classes                      text[] NOT NULL DEFAULT '{}',
    criticality                       text NOT NULL CHECK (criticality IN ('critical','high','medium','low')),
    risk_tier                         text CHECK (risk_tier IN ('critical','high','medium','low')),
    classification_rationale          text,
    classified_at                     timestamptz,
    classified_by                     text,
    contract_ref                      text,
    security_terms_ref                text,
    security_requirements_in_agreement boolean NOT NULL DEFAULT false,
    dpa_in_place                      boolean NOT NULL DEFAULT false,
    access_to_systems                 boolean NOT NULL DEFAULT false,
    access_reviewed_at                timestamptz,
    concentration_note                text,
    concentration_assessed_at         timestamptz,
    notes                             text NOT NULL DEFAULT '',
    created_at                        timestamptz NOT NULL DEFAULT now(),
    updated_at                        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name)
);

CREATE INDEX IF NOT EXISTS suppliers_tenant_criticality_idx ON suppliers (tenant_id, criticality);
CREATE INDEX IF NOT EXISTS suppliers_tenant_category_idx    ON suppliers (tenant_id, category);

-- Every tenant table in this platform is RLS-forced; a supplier register is commercially sensitive
-- (it discloses where a customer's data lives), so it must never be readable across tenants.
ALTER TABLE suppliers ENABLE ROW LEVEL SECURITY;
ALTER TABLE suppliers FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS gds_suppliers_tenant ON suppliers;
CREATE POLICY gds_suppliers_tenant ON suppliers
    USING (tenant_id = nullif(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('gds.tenant_id', true), '')::uuid);
