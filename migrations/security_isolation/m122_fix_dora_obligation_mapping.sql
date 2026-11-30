-- m122: correct a legal obligation that pointed at a DORA control which does not exist.
--
-- m121 mapped the DORA Art.11 obligation to control_ref 'Art.11'. The register has Art.11(2), Art.11(4) and Art.11(6)
-- and no bare 'Art.11', so the obligation referenced a control nobody assessed. The legal_obligations collector caught
-- it on its first run - which is the whole point of requiring every obligation to point at a control that exists: a
-- plausible-looking reference reads as coverage. Art.11(2) is "Business continuity policy", which is what the
-- obligation is about, and it passes.
--
-- Applied migrations are never edited, so the correction lands here rather than in m121.

UPDATE legal_obligations
   SET control_ref = 'Art.11(2)',
       notes = 'Measured by the business continuity policy control, which is backed by the automated backup and its '
               'restore drill. Corrected from a bare Art.11 reference that no control matched.',
       updated_at = now()
 WHERE regulation = 'DORA' AND article = 'Art.11' AND control_ref = 'Art.11';
