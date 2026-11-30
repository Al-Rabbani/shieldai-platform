"""The supplier register must answer its controls from data, and an empty register must FAIL.

These controls sat unmeasurable because no supplier record existed. Now that one does, the risk moves:
a collector that reads an empty table and says "nothing to report" would turn an absent inventory into a
clean verdict. Every test here feeds a fabricated psql result, so it proves the judgement rather than the
state of this host's database.
"""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "assess_compliance.py"


def load():
    spec = importlib.util.spec_from_file_location("ac_suppliers", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rows(*rows):
    # name|criticality|risk_tier|services|sec_terms|access|reviewed|conc_at|conc|rationale
    return "\n".join("|".join(r) for r in rows)


GOOD = ("Acme", "critical", "critical", "does a thing", "t", "t", "2026-11-01", "2026-11-01", "note", "why", "retain", "https://example.test/dpa")


def test_an_empty_register_is_a_failure_not_a_pass(monkeypatch):
    mod = load()
    monkeypatch.setattr(mod, "psql", lambda *a, **k: "")
    for fn in (mod.chk_supplier_inventory, mod.chk_supplier_risk_classification, mod.chk_supplier_concentration):
        assert fn()["verdict"] == "fail", f"{fn.__name__} must fail on an empty register"


def test_inventory_passes_only_when_every_supplier_says_what_it_supplies(monkeypatch):
    mod = load()
    monkeypatch.setattr(mod, "psql", lambda *a, **k: _rows(GOOD))
    assert mod.chk_supplier_inventory()["verdict"] == "pass"
    blank = ("Acme", "critical", "critical", "", "t", "t", "2026-11-01", "2026-11-01", "note", "why", "retain", "https://example.test/dpa")
    monkeypatch.setattr(mod, "psql", lambda *a, **k: _rows(blank))
    assert mod.chk_supplier_inventory()["verdict"] == "fail"


def test_one_material_supplier_without_security_terms_fails_the_control(monkeypatch):
    mod = load()
    monkeypatch.setattr(mod, "psql", lambda *a, **k: _rows(GOOD))
    assert mod.chk_supplier_security_terms()["verdict"] == "pass"
    missing = ("Beta", "high", "high", "does another thing", "f", "f", "", "2026-11-01", "note", "why", "retain", "https://example.test/dpa")
    monkeypatch.setattr(mod, "psql", lambda *a, **k: _rows(GOOD, missing))
    r = mod.chk_supplier_security_terms()
    assert r["verdict"] == "fail"
    assert r["observed"]["with_security_terms"] == 1 and r["observed"]["critical_or_high"] == 2


def test_access_review_fails_when_a_supplier_with_access_was_never_reviewed(monkeypatch):
    mod = load()
    unreviewed = ("Gamma", "critical", "critical", "runs the estate", "t", "t", "", "2026-11-01", "note", "why", "retain", "https://example.test/dpa")
    monkeypatch.setattr(mod, "psql", lambda *a, **k: _rows(unreviewed))
    r = mod.chk_supplier_access_review()
    assert r["verdict"] == "fail"
    assert r["observed"]["with_access"] == 1 and r["observed"]["reviewed"] == 0


def test_the_mapped_controls_all_name_a_collector_that_exists():
    mod = load()
    for check in ("supplier_inventory", "supplier_security_terms", "supplier_risk_classification",
                  "supplier_access_review", "supplier_concentration"):
        assert check in mod.COLLECTORS, f"{check} is mapped in the catalogue but has no collector"
    mapped = [c for c in mod.CATALOG if c[4] in set(mod.COLLECTORS) and str(c[4]).startswith("supplier")]
    assert len(mapped) >= 5, f"expected the supplier controls to be mapped, found {len(mapped)}"


def test_a_timestamp_without_a_decision_does_not_count_as_reviewed(monkeypatch):
    """A date proves someone looked; only a decision says what they concluded.

    nis2 Art.21.2.d.5 asks whether supplier access is controlled AND reviewed, so a row carrying
    access_reviewed_at but no decision must not satisfy it - that is the same unfalsifiable claim as a
    control marked pass with nothing measured.
    """
    mod = load()
    dated_only = ("Delta", "critical", "critical", "holds the keys", "t", "t", "2026-11-01", "2026-11-01", "note", "why", "", "")
    monkeypatch.setattr(mod, "psql", lambda *a, **k: _rows(dated_only))
    r = mod.chk_supplier_access_review()
    assert r["verdict"] == "fail"
    assert r["observed"]["reviewed"] == 0 and r["observed"]["with_access"] == 1


def test_a_ticked_box_without_a_reference_does_not_satisfy_the_control(monkeypatch):
    """The flag is an assertion; the reference is the evidence.

    Marking security_requirements_in_agreement true with no document recorded is exactly the inflation
    this register exists to prevent - an auditor cannot open a boolean.
    """
    mod = load()
    box_ticked_only = ("Epsilon", "critical", "critical", "holds data", "t", "f", "", "2026-11-01", "note", "why", "retain", "")
    monkeypatch.setattr(mod, "psql", lambda *a, **k: _rows(box_ticked_only))
    r = mod.chk_supplier_security_terms()
    assert r["verdict"] == "fail"
    assert r["observed"]["with_security_terms"] == 0 and r["observed"]["critical_or_high"] == 1
