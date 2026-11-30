"""Guards for the AI governance cluster (NIST AI RMF GOVERN/MAP/MEASURE).

The temptation in AI governance is to write a policy that reads well and measure nothing. These guards keep the five
collectors measuring the registry, keep the legal register pointing at controls that exist, and keep the roles record
honest about being one person.
"""
import re
from pathlib import Path
import importlib.util

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
SEED = ROOT / "seed_ai_governance.sql"
OBLIGATIONS = ROOT / "migrations/security_isolation/m121_legal_obligations.sql"


def _module():
    spec = importlib.util.spec_from_file_location("assess_ai_guard", ASSESS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_an_ai_system_without_an_owner_fails():
    module = _module()
    result = module.chk_ai_system_owner("5|4|4|1")
    assert result["verdict"] == "fail"
    assert "no named accountable owner" in result["detail"]


def test_an_owner_assignment_without_a_date_fails():
    """Ownership that cannot be shown to predate the system's use is a claim made after the fact."""
    module = _module()
    result = module.chk_ai_system_owner("5|5|3|0")
    assert result["verdict"] == "fail"
    assert "no date" in result["detail"]


def test_an_ai_system_without_a_purpose_fails():
    module = _module()
    result = module.chk_ai_system_purpose("5|5|5|30")
    assert result["verdict"] == "fail"
    assert "does not describe a use" in result["detail"]


def test_an_unclassified_ai_system_fails_the_roles_control():
    """Without a risk class the obligations that follow from it cannot be determined."""
    module = _module()
    result = module.chk_ai_system_roles("5|5|5|2")
    assert result["verdict"] == "fail"
    assert "unclassified" in result["detail"]


def test_a_metrics_document_that_hides_its_gaps_fails():
    """A metrics list implying output-quality coverage while counting invocations is worse than no list."""
    module = _module()
    result = module.chk_ai_metrics_approach("5|5|1|4000|0")
    assert result["verdict"] == "fail"
    assert "does not state what is NOT measured" in result["detail"]


def test_a_missing_metrics_document_fails():
    module = _module()
    result = module.chk_ai_metrics_approach("5|5|0|0|0")
    assert result["verdict"] == "fail"
    assert "does not exist" in result["detail"]


def test_an_obligation_pointing_at_a_control_that_does_not_exist_fails():
    """This is the defect that caught a bare DORA Art.11 reference on the collector's first run."""
    module = _module()
    result = module.chk_legal_obligations("14|14|14|0|0|0|1")
    assert result["verdict"] == "fail"
    assert "not in the register" in result["detail"]


def test_an_overdue_obligation_review_fails():
    module = _module()
    result = module.chk_legal_obligations("14|14|14|0|0|2|0")
    assert result["verdict"] == "fail"
    assert "past their review date" in result["detail"]


def test_the_collector_actually_checks_the_mapped_control_exists():
    src = ASSESS.read_text()
    body = src[src.index("def chk_legal_obligations"):]
    body = body[:body.index("\n\ndef ")]
    assert "NOT EXISTS (SELECT 1 FROM compliance_assessments" in body, \
        "the collector must verify the mapped control exists, not merely that a reference is present"


def test_the_roles_record_does_not_invent_a_team():
    """A one-person company must record one person holding every role, not a fictional review board."""
    seed = SEED.read_text()
    emails = set(re.findall(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", seed))
    assert emails == {"president@globaldigitalstreams.com"}, f"the seed names someone who does not exist: {emails}"
    assert "One person holds every role" in seed
    assert "does not exist here and is not claimed" in seed


def test_every_ai_system_seeded_states_a_classification_basis():
    """A risk class with no stated reason is an assertion, and the EU AI Act obligations follow from it."""
    seed = SEED.read_text()
    blocks = seed.split("UPDATE ai_models SET")[1:]
    assert len(blocks) >= 5, f"expected the five live call sites, found {len(blocks)}"
    for block in blocks:
        assert "classification_basis = " in block, "a seeded system has no classification basis"
        assert "human_oversight = " in block, "a seeded system records no human oversight"


def test_nist_ai_rmf_is_not_listed_as_a_legal_obligation():
    """It is a voluntary framework. Listing it as law would inflate the register."""
    sql = OBLIGATIONS.read_text()
    values = sql[sql.index("CROSS JOIN (VALUES"):]
    assert "NIST AI RMF" not in values
    for regulation in ("NIS2", "DORA", "GDPR", "EU AI Act"):
        assert f"'{regulation}'" in values, f"{regulation} is missing from the legal register"
