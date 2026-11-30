-- m103: match the isolation pattern every other tenant table already uses.
--
-- WHY: m102 wrote tenant_id = current_setting('gds.tenant_id', true)::uuid. When the setting is an EMPTY
-- STRING rather than unset, ''::uuid raises instead of filtering, so an unbound session hit an error on this
-- table instead of cleanly seeing nothing. The proven pattern on the other tables wraps the setting in
-- NULLIF(..., ''), which turns an unbound or empty session into NULL, and NULL never matches a tenant_id.
DROP POLICY IF EXISTS cah_tenant_isolation ON compliance_assessment_history;
CREATE POLICY cah_tenant_isolation ON compliance_assessment_history
    USING (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid)
    WITH CHECK (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid);
