-- m110: a data inventory with a classification and the rule that produced it, for every table.
--
-- WHY: nist_csf ID.AM-07 asks for an inventory of data and its metadata, and iso27001 8.11/8.12 depend on knowing
-- which data is sensitive before masking or DLP can mean anything. The platform holds 117 public tables and had no
-- inventory and no classification at all - six scattered columns mentioned "classif" and nothing used them. A label
-- applied by hand would be unauditable, so the rule that produced each label is stored beside it and the classifier
-- is deterministic, so a table cannot drift into a different class without the rule changing.
CREATE TABLE IF NOT EXISTS data_inventory (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    table_name text NOT NULL,
    classification text NOT NULL,
    rationale text NOT NULL,
    row_count bigint,
    column_count integer,
    matched_signals text[],
    classified_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, table_name)
);

CREATE INDEX IF NOT EXISTS idx_data_inventory_class ON data_inventory (tenant_id, classification);

ALTER TABLE data_inventory ENABLE ROW LEVEL SECURITY;
ALTER TABLE data_inventory FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS data_inventory_tenant ON data_inventory;
CREATE POLICY data_inventory_tenant ON data_inventory
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON data_inventory TO gds;
