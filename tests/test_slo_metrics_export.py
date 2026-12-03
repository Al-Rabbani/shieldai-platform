"""The SLO metrics export is the only thing that makes the objectives alertable.

If this write silently stops, every Prometheus series freezes at its last value and a frozen "met" is indistinguishable
from a healthy platform. So the export is tested for content, for the no-measurement case, and for never raising.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ops" / "slo_check.py"


def _module():
    spec = importlib.util.spec_from_file_location("gds_slo_check_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_exports_every_objective_with_its_target(tmp_path, monkeypatch):
    mod = _module()
    monkeypatch.setattr(mod, "TEXTFILE", str(tmp_path / "gds_slo.prom"))
    mod.write_metrics([
        {"id": "api_availability", "status": "met", "actual": 100.0, "target": 99.5, "unit": "%"},
        {"id": "approval_timeliness", "status": "at_risk", "actual": 95.0, "target": 95.0, "unit": "%"},
        {"id": "scanner_freshness", "status": "breached", "actual": 79.0, "target": 100.0, "unit": "%"},
    ])

    text = (tmp_path / "gds_slo.prom").read_text()
    assert 'gds_slo_actual{objective="api_availability"} 100.0' in text
    assert 'gds_slo_target{objective="api_availability"} 99.5' in text
    assert 'gds_slo_state{objective="scanner_freshness",state="breached"} 1' in text
    assert 'gds_slo_state{objective="scanner_freshness",state="met"} 0' in text
    # The aggregate the dashboard's headline panel reads.
    assert 'gds_slo_state{objective="__all__",state="breached"} 1' in text
    assert 'gds_slo_state{objective="__all__",state="met"} 1' in text
    assert "gds_slo_measured_timestamp_seconds" in text


def test_an_unmeasured_objective_exports_no_value_rather_than_zero(tmp_path, monkeypatch):
    """A missing measurement must not look like a measured failure: 0 would read as a real, terrible number."""
    mod = _module()
    monkeypatch.setattr(mod, "TEXTFILE", str(tmp_path / "gds_slo.prom"))
    mod.write_metrics([{"id": "api_latency", "status": "at_risk", "actual": None, "target": 800.0, "unit": "ms"}])

    text = (tmp_path / "gds_slo.prom").read_text()
    assert 'gds_slo_actual{objective="api_latency"}' not in text
    assert 'gds_slo_target{objective="api_latency"} 800.0' in text


def test_a_failed_write_never_raises_into_the_check(tmp_path, monkeypatch):
    """Bookkeeping must not fail the measurement: an unwritable path returns a message, not an exception."""
    mod = _module()
    monkeypatch.setattr(mod, "TEXTFILE", str(tmp_path / "no" / "such" / "dir" / "x.prom"))
    monkeypatch.setattr(mod.os, "makedirs", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only")))

    message = mod.write_metrics([{"id": "api_availability", "status": "met", "actual": 100.0, "target": 99.5}])
    assert "could not write metrics" in message


def test_the_check_writes_metrics_before_it_decides_whether_to_alert():
    """The export must happen on every run, including runs where nothing is breached: otherwise the series only
    update when something is already wrong, and a quiet period looks like a dead exporter."""
    src = SCRIPT.read_text()
    export_at = src.index("write_metrics(objectives)")
    alert_at = src.index("breach_alerts(report)")
    assert export_at < alert_at, "the metrics export must not be conditional on a breach"
