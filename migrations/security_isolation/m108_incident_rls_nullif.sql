-- m108: the incident tables must return nothing to an unbound session, not raise.
--
-- WHY: m107 compared tenant_id against current_setting('gds.tenant_id', true)::uuid. After a session reset that
-- setting yields an EMPTY STRING rather than NULL, so the cast raised "invalid input syntax for type uuid" and an
-- unbound session got an error where every other tenant table gives an empty result. The tenant-isolation suite
-- caught it. NULLIF turns the empty string into NULL, so the comparison is NULL and no rows are visible.
--
-- Applied as a new migration rather than editing m107, because editing an applied migration is how a rebuild
-- silently diverges from production. m107 stays as it was applied; this corrects it.
DROP POLICY IF EXISTS incident_inv_tenant ON incident_investigations;
CREATE POLICY incident_inv_tenant ON incident_investigations
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS incident_tl_tenant ON incident_timeline;
CREATE POLICY incident_tl_tenant ON incident_timeline
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS incident_cont_tenant ON incident_containment_actions;
CREATE POLICY incident_cont_tenant ON incident_containment_actions
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);
