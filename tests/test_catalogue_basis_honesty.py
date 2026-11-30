"""A control must not be wired to evidence while its own basis text denies that evidence exists.

Measured 30 Nov 2026: nis2 Art.21.2.c.4 was mapped to the new dr_plan collector and passed, while its basis still
read "Requires a DR plan document; not versioned here." The nist_csf catalogue had a guard against exactly this;
the main catalogue had none, so the contradiction shipped and was only noticed by reading the row.
"""
import ast
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "scripts/ops/assess_compliance.py"
DENIALS = ("requires", "not evidenced", "not held", "no evidence")


def load_main():
    spec = importlib.util.spec_from_file_location("assess_basis_guard", MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main_rows():
    """Read the catalogue out of the source rather than importing it, so a rename cannot hide the rows."""
    tree = ast.parse(MAIN.read_text())
    rows = []
    for node in ast.walk(tree):
        if isinstance(node, ast.List):
            for elt in node.elts:
                if isinstance(elt, ast.Tuple) and len(elt.elts) == 7:
                    try:
                        vals = [ast.literal_eval(e) for e in elt.elts]
                    except Exception:
                        continue
                    if all(isinstance(v, str) for v in vals[:3]):
                        rows.append(vals)
    return rows


def test_the_main_catalogue_was_actually_read():
    """If the shape of the catalogue changes, fail loudly rather than measure nothing."""
    rows = main_rows()
    assert len(rows) > 100, f"only {len(rows)} catalogue rows parsed; the guard is not seeing the catalogue"


def test_no_row_denies_the_evidence_it_is_mapped_to():
    bad = []
    for fw, ref, _title, _cat, check, _sev, basis in main_rows():
        if check and isinstance(basis, str) and basis.lower().startswith(DENIALS):
            bad.append(f"{fw} {ref} -> {check}: {basis[:50]}")
    assert not bad, "mapped to evidence while the basis denies it: " + "; ".join(bad)


def test_every_named_collector_exists():
    collectors = set(load_main().COLLECTORS)
    bad = [f"{ref} -> {check}" for _fw, ref, _t, _c, check, _s, _b in main_rows()
           if check and check not in collectors]
    assert not bad, f"rows name collectors that do not exist: {bad}"


def test_no_two_controls_share_identical_basis_text():
    """A duplicated basis means a patch landed on the wrong row.

    Measured 30 Nov 2026: a regex intended for ID.AM-02 wrote its evidence onto ID.AM-03, because ID.AM-02's basis
    is a two-part string literal that the pattern could not span. ID.AM-02 then kept a basis saying there was no
    inventory while the evidence text sat on a control with no collector. Nothing caught it; this does.
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "csf_dup_guard", Path(__file__).resolve().parents[1] / "scripts/ops/catalogue_nist_csf.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = []
    for name in dir(mod):
        val = getattr(mod, name)
        if isinstance(val, (list, tuple)) and val and isinstance(val[0], (list, tuple)):
            if len(val[0]) == 7:
                rows.extend(val)
    assert len(rows) > 50, f"only {len(rows)} rows parsed; the guard is not seeing the catalogue"
    seen = {}
    dupes = []
    for _fw, ref, _t, _c, _chk, _s, basis in rows:
        if not isinstance(basis, str):
            continue
        if basis in seen:
            dupes.append(f"{seen[basis]} and {ref} share the same basis text")
        seen[basis] = ref
    assert not dupes, "; ".join(dupes)
