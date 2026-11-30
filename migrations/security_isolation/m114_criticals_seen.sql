-- m114: separate "the criticals this release carried" from "the criticals this release introduced".
--
-- m113 stored only the delta, so the second release compared against an empty set and would have blocked on debt it
-- inherited rather than introduced. The baseline has to be the previous release's full set; the delta is for the
-- report. Two columns, two meanings, because a gate that blocks on inherited debt gets switched off.
ALTER TABLE release_records ADD COLUMN IF NOT EXISTS criticals_seen jsonb;
