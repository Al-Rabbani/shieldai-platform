"""ID.AM-08 must measure coverage and freshness, not merely that rows exist.

Row format: components|past_eol|past_eol_without_plan|approaching|unknown|age_hours|past_eol_names
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
SCRIPT = ROOT / "scripts/ops/lifecycle_register.py"
CRON = ROOT / "config/cron/root.crontab"
DEPLOY = ROOT / "scripts/ops/deploy.sh"


def collector():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ac", str(ASSESS))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.COLLECTORS["component_lifecycle"]


def test_a_tracked_estate_with_a_plan_passes_and_names_the_risk():
    r = collector()("12|1|0|0|8|1.0|python-system")
    assert r["verdict"] == "pass"
    # A pass must not read as "everything is supported".
    assert "STILL PAST END OF LIFE" in r["detail"]
    assert "python-system" in r["detail"]
    assert "tracked is not fixed" in r["detail"]


def test_past_end_of_life_without_a_plan_fails():
    r = collector()("12|1|1|0|8|1.0|python-system")
    assert r["verdict"] == "fail"
    assert "no recorded migration plan" in r["detail"]


def test_a_stale_register_fails():
    r = collector()("12|0|0|0|8|72.0|")
    assert r["verdict"] == "fail"
    assert "hours old" in r["detail"]


def test_an_empty_register_is_not_evidence():
    r = collector()("0|0|0|0|0|1.0|")
    assert r["verdict"] == "not_tested"


def test_unsourceable_components_are_counted_not_hidden():
    r = collector()("12|0|0|0|8|1.0|")
    assert r["verdict"] == "pass"
    assert "8 carry no sourceable lifecycle" in r["detail"]


def test_the_collector_does_not_shadow_the_unknown_helper():
    """An unpack named `unknown` made the module helper uncallable and the control reported a TypeError, not a verdict."""
    src = ASSESS.read_text()
    start = src.index("def chk_component_lifecycle(")
    end = src.index("\n\nCOLLECTORS = {", start)
    body = src[start:end]
    assert "unknown = " not in body, "a local named unknown() shadows the module helper"
    assert "unknown_count" in body


def test_eol_dates_are_sourced_not_hardcoded():
    """A date typed into a script is a memory that rots; every date must come from the lifecycle source."""
    src = SCRIPT.read_text()
    assert "endoflife.date" in src
    import re
    assert not re.search(r"['\"]20\d\d-\d\d-\d\d['\"]", src), "a hardcoded date was found in the register script"


def test_the_register_is_scheduled_and_installed():
    assert "lifecycle_register.py" in DEPLOY.read_text()
    assert "lifecycle_register.py" in CRON.read_text()
