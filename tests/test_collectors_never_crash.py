"""A collector that cannot measure must report not_tested, never abort the assessment.

Measured 30 Nov 2026: CI has no PostgreSQL and the psql helper raised RuntimeError, so the whole
compliance assessment died on the first database-backed collector. In production the database is always
present, which is exactly why this could sit unnoticed until a degraded host or a clean rebuild hit it.
"""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "assess_compliance.py"


def load():
    spec = importlib.util.spec_from_file_location("assess_compliance_guard", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_broken_dependency_yields_not_tested_not_an_exception(monkeypatch):
    """Every collector that actually depends on the database must degrade, whichever order it sits in.

    The original version assumed the FIRST collector in the registry was database-backed, which stopped being
    true the moment a filesystem-backed collector was registered. This version detects dependence by watching
    for a psql call, so it cannot be satisfied by a collector that never touches the database.
    """
    mod = load()
    touched = []

    def boom(*a, **k):
        touched.append(1)
        raise RuntimeError("psql failed: no server")

    monkeypatch.setattr(mod, "psql", boom)
    degraded = 0
    for name in mod.COLLECTORS:
        before = len(touched)
        result = mod.collect(name)
        assert result["verdict"] in {"pass", "fail", "not_tested"}, name
        if len(touched) > before:
            assert result["verdict"] == "not_tested", f"{name} must degrade to not_tested, got {result['verdict']}"
            assert result["detail"], "a not_tested verdict must carry its reason"
            assert isinstance(result["observed"], dict)
            degraded += 1
    assert degraded >= 1, "no collector proved database-backed, so this guard measured nothing"


def test_every_collector_is_wrapped(monkeypatch):
    mod = load()
    def boom(*a, **k):
        raise RuntimeError("unavailable")
    monkeypatch.setattr(mod, "psql", boom)
    for name in mod.COLLECTORS:
        r = mod.collect(name)
        assert r["verdict"] in {"pass", "fail", "not_tested"}, name
