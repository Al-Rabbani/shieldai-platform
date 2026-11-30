"""A gap in the register must say what is missing.

Measured 30 Nov 2026: all 88 unevidenced controls read {"_detail": "no automated check defined for this control"}.
The catalogue already carried a per-control basis saying exactly what evidence was missing and the writer discarded
it, so the register listed 88 gaps and not one reason a reader could act on. This was fixed once before (28 Nov) and
had come back, so the rule is pinned here rather than left to the writer.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ops/assess_compliance.py"

spec = importlib.util.spec_from_file_location("assess_unevidenced_guard", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

GENERIC = "no automated check defined for this control"


def test_the_basis_becomes_the_reason():
    observed, detail = mod.unevidenced("Requires a documented ICT risk framework; none exists.")
    assert observed["reason"] == "Requires a documented ICT risk framework; none exists."
    assert observed["evidence_needed"] == observed["reason"]
    assert detail == observed["reason"]


def test_a_missing_basis_still_produces_a_reason_that_names_the_gap():
    for basis in (None, "", "   "):
        observed, detail = mod.unevidenced(basis)
        assert observed["reason"] and observed["reason"] != GENERIC
        assert "no collector measures this control yet" in observed["reason"]
        assert detail == observed["reason"]


def test_the_writer_no_longer_emits_the_generic_reason():
    """The string is the symptom: it says a check is absent, not what evidence is missing."""
    src = SCRIPT.read_text()
    assert GENERIC not in src, "the writer still produces a reason that names nothing"


def test_every_unevidenced_control_has_a_basis_to_show():
    """If a check-less control has no basis, the register would fall back to a reason nobody wrote."""
    blank = [(r[0], r[1]) for r in mod.CATALOG if not r[4] and not (r[6] or "").strip()]
    assert not blank, f"controls with no collector and no basis, so no reason can be shown: {blank}"
