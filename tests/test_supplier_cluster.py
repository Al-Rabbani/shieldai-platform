"""The supplier and AI collectors must be able to fail, and a 401 must count as an answer.

Each branch is the reason the control exists: terms nobody agreed to, a supplier nobody probes, a critical supplier
adopted without an assessment.
"""
import importlib.util
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
PROBE = ROOT / "scripts/ops/supplier_health.py"
CRON = ROOT / "config/cron/root.crontab"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assess = load(ASSESS, "assess_supplier_guard")
probe_mod = load(PROBE, "supplier_health_guard")


# ---------------------------------------------------------------- third-party AI terms
def test_ai_terms_fails_without_a_terms_reference():
    result = assess.chk_ai_supplier_terms("1|1|0|0|0")
    assert result["verdict"] == "fail"
    assert "no security-terms reference" in result["detail"]


def test_ai_terms_fails_when_requirements_were_never_agreed():
    result = assess.chk_ai_supplier_terms("1|0|1|0|0")
    assert result["verdict"] == "fail"
    assert "security requirements apply" in result["detail"]


def test_ai_terms_fails_when_verification_is_older_than_a_year():
    result = assess.chk_ai_supplier_terms("1|0|0|1|0")
    assert result["verdict"] == "fail"
    assert "last year" in result["detail"]


def test_ai_terms_fails_without_a_recorded_basis():
    """A click-through acceptance is legitimate; an acceptance nobody can describe is not."""
    result = assess.chk_ai_supplier_terms("1|0|0|0|1")
    assert result["verdict"] == "fail"
    assert "basis for the acceptance" in result["detail"]


def test_ai_terms_passes_only_when_all_four_hold():
    assert assess.chk_ai_supplier_terms("1|0|0|0|0")["verdict"] == "pass"


def test_ai_terms_is_unknown_with_no_ai_supplier_registered():
    assert assess.chk_ai_supplier_terms("0|0|0|0|0")["verdict"] == "not_tested"


# ---------------------------------------------------------------- third-party AI monitoring
def test_ai_monitoring_fails_without_a_risk_tier():
    result = assess.chk_ai_supplier_monitoring("1|1|0|0")
    assert result["verdict"] == "fail"
    assert "no risk tier" in result["detail"]


def test_ai_monitoring_fails_when_the_review_is_older_than_a_year():
    result = assess.chk_ai_supplier_monitoring("1|0|1|0")
    assert result["verdict"] == "fail"


def test_ai_monitoring_fails_when_the_provider_was_not_probed():
    """Assessed once is not monitored."""
    result = assess.chk_ai_supplier_monitoring("1|0|0|1")
    assert result["verdict"] == "fail"
    assert "not answered a probe in 26 hours" in result["detail"]


def test_ai_monitoring_passes_when_reviewed_and_probed():
    assert assess.chk_ai_supplier_monitoring("1|0|0|0")["verdict"] == "pass"


# ---------------------------------------------------------------- provider monitoring
def test_supplier_monitoring_fails_when_a_critical_provider_was_never_probed():
    result = assess.chk_supplier_monitoring("8|1|0|9")
    assert result["verdict"] == "fail"
    assert "discovered by a user" in result["detail"]


def test_supplier_monitoring_fails_when_a_probe_failed():
    result = assess.chk_supplier_monitoring("8|0|1|9")
    assert result["verdict"] == "fail"
    assert "failed their most recent probe" in result["detail"]


def test_supplier_monitoring_states_its_own_limitation():
    """Reachability of one endpoint is not full service health, and the evidence must say so."""
    result = assess.chk_supplier_monitoring("8|0|0|9")
    assert result["verdict"] == "pass"
    assert "not full service health" in result["detail"]
    assert result["observed"]["stated_limitation"]


def test_supplier_monitoring_is_unknown_with_no_critical_supplier():
    assert assess.chk_supplier_monitoring("0|0|0|0")["verdict"] == "not_tested"


# ---------------------------------------------------------------- pre-acquisition assessment
def test_pre_assessment_fails_when_nobody_recorded_the_decision():
    result = assess.chk_supplier_pre_assessment("5|0|0|0|1")
    assert result["verdict"] == "fail"
    assert "nobody recorded the decision" in result["detail"]


def test_pre_assessment_fails_without_a_rationale():
    result = assess.chk_supplier_pre_assessment("5|1|0|0|0")
    assert result["verdict"] == "fail"
    assert "rationale for being critical" in result["detail"]


def test_pre_assessment_fails_without_a_terms_reference():
    result = assess.chk_supplier_pre_assessment("5|0|1|0|0")
    assert result["verdict"] == "fail"


def test_pre_assessment_fails_without_a_concentration_assessment():
    result = assess.chk_supplier_pre_assessment("5|0|0|1|0")
    assert result["verdict"] == "fail"
    assert "concentration" in result["detail"]


def test_pre_assessment_passes_when_the_classification_is_complete():
    assert assess.chk_supplier_pre_assessment("5|0|0|0|0")["verdict"] == "pass"


# ---------------------------------------------------------------- probe semantics
class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        code = {"/unauthorised": 401, "/missing": 404, "/broken": 503}.get(self.path, 200)
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


def _server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_a_401_counts_as_an_answer_and_a_503_does_not():
    """Most provider APIs refuse an unauthenticated call. That refusal proves the service is there."""
    server = _server()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        status, _, reachable, error = probe_mod.probe(f"{base}/unauthorised")
        assert (status, reachable, error) == (401, True, None)
        status, _, reachable, _ = probe_mod.probe(f"{base}/missing")
        assert (status, reachable) == (404, True)
        status, _, reachable, error = probe_mod.probe(f"{base}/broken")
        assert reachable is False and error == "HTTP 503"
    finally:
        server.shutdown()


def test_no_response_is_down_rather_than_unknown():
    status, _, reachable, error = probe_mod.probe("http://127.0.0.1:1/nothing-listens")
    assert status is None
    assert reachable is False
    assert error


def test_the_probe_is_scheduled_and_executable():
    assert "supplier_health.py" in CRON.read_text(), "an unscheduled probe leaves the monitoring controls failing"
    assert PROBE.stat().st_mode & stat.S_IXUSR
