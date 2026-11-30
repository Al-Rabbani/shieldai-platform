-- m099: the supplier access review needs a recorded decision.
--
-- WHY: access_reviewed_at alone proves a timestamp, not a judgement. nis2 Art.21.2.d.5 asks whether supplier
-- access to systems is CONTROLLED and reviewed, so the register must state what the review concluded per
-- supplier (retain, reduce or revoke) and on what evidence. A date with no decision is the same unfalsifiable
-- claim as a control marked pass with no measurement.
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS access_review_decision text
    CHECK (access_review_decision IS NULL OR access_review_decision IN ('retain','reduce','revoke'));
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS access_review_evidence text;
