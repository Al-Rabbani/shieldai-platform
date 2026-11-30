-- m098: grant the application role access to the supplier register.
--
-- WHY THIS IS ITS OWN MIGRATION: m097 created the table, and the app role then failed with
-- "permission denied for table suppliers" on the very first insert. A CREATE TABLE does not carry an
-- implicit grant for a non-owner role, so every table-creating migration must grant explicitly or the
-- table exists and is unusable - which reads at runtime as a broken feature rather than a missing grant.
-- Kept separate so it applies even though m097 is already recorded.

GRANT SELECT, INSERT, UPDATE, DELETE ON suppliers TO gds;
