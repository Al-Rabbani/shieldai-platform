-- m102: the review history is a tenant table, so it must be isolated like every other one.
--
-- WHY: m101 created compliance_assessment_history with a tenant_id and no row level security. The platform's own
-- rls_forced guard caught it immediately and six controls went red - which is the guard working, not a
-- false alarm: a tenant table without FORCE RLS is readable across tenants by any role that can select from it.
ALTER TABLE compliance_assessment_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE compliance_assessment_history FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS cah_tenant_isolation ON compliance_assessment_history;
CREATE POLICY cah_tenant_isolation ON compliance_assessment_history
    USING (tenant_id = current_setting('gds.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('gds.tenant_id', true)::uuid);
