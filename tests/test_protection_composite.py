"""Guards for the DORA Art.9(2) composite mapping.

A composite clause is where a register quietly starts lying: one row that reads "protection and prevention" and passes
because nobody looked inside it. These guards keep it pointing at real measurements.
"""
from pathlib import Path
import importlib.util

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"


def _module():
    spec = importlib.util.spec_from_file_location("assess_composite_guard", ASSESS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_named_constituent_is_a_real_registered_collector():
    """A mapping that points at a collector nobody wrote reads as coverage while measuring nothing."""
    module = _module()
    named = [name for name, _ in module.PROTECTION_CONSTITUENTS]
    missing = [n for n in named if n not in module.COLLECTORS]
    assert not missing, f"these constituents name a collector that does not exist: {missing}"
    assert len(named) >= 5, "the clause names several protections; a shorter list is not the clause"


def test_a_constituent_with_no_measurement_fails_rather_than_passing():
    module = _module()
    width = len(module.PROTECTION_CONSTITUENTS)
    result = module.chk_protection_prevention_composite("|".join(["pass"] * (width - 1) + ["missing"]))
    assert result["verdict"] == "fail"
    assert "no measurement at all" in result["detail"]


def test_one_failing_constituent_fails_the_composite_and_is_named():
    module = _module()
    row = ["pass"] * len(module.PROTECTION_CONSTITUENTS)
    row[2] = "fail"
    result = module.chk_protection_prevention_composite("|".join(row))
    assert result["verdict"] == "fail"
    assert module.PROTECTION_CONSTITUENTS[2][0] in result["detail"]


def test_all_passing_constituents_pass():
    module = _module()
    row = "|".join(["pass"] * len(module.PROTECTION_CONSTITUENTS))
    result = module.chk_protection_prevention_composite(row)
    assert result["verdict"] == "pass"
    assert result["observed"]["ufw_default_deny"] == "pass"
