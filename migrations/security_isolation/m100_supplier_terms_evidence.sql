-- m100: record WHICH document carries the security obligation, and on what basis it binds.
--
-- WHY: nis2 Art.21.2.d.2 asks whether security requirements are included in supplier agreements. A bare
-- boolean cannot be audited - it says yes without saying which document, which clause, or why it binds GDS.
-- These columns make the claim checkable: the reference points at the published agreement in force, the
-- clause names where the security obligation sits, and the basis states whether it binds by click-through
-- acceptance or by a negotiated instrument. A negotiated master agreement would supersede the basis and must
-- be recorded here, which is why the field exists rather than being assumed.
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS terms_acceptance_basis text;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS terms_verified_at timestamptz;
