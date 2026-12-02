"""The risk register must reconcile with the estate, and a re-score must never overwrite a decision.

Measured 30 Nov 2026 while building it: nis2 Art.21.1.b had read "Requires a risk register; none is held in this
platform" for the life of the register. A register typed by hand would have closed that control without measuring
anything, so the derivation is pinned here: likelihood must come from exploitation evidence rather than severity,
and the three columns that carry a human decision must not appear in the re-score path.
"""
import importlib.util
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
BUILDER = ROOT / "scripts/ops/build_risk_register.py"

spec = importlib.util.spec_from_file_location("assess_risk_guard", ASSESS)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

bspec = importlib.util.spec_from_file_location("build_risk_guard", BUILDER)
builder = importlib.util.module_from_spec(bspec)
bspec.loader.exec_module(builder)


# ---------------------------------------------------------------- the scoring rules
def test_likelihood_leads_with_exploitation_evidence_not_severity():
    assert builder.likelihood(2, 0.9, 9.9)[0] == 5, "a KEV listing must dominate every other signal"
    assert builder.likelihood(0, 0.12, 9.9)[0] == 4
    assert builder.likelihood(0, 0.013, 9.8)[0] == 3
    assert builder.likelihood(0, 0.0, 8.1)[0] == 3
    assert builder.likelihood(0, 0.0, 4.0)[0] == 2
    assert builder.likelihood(None, None, None)[0] == 2


def test_impact_follows_the_worst_finding_and_public_exposure_raises_it_once():
    assert builder.impact(1, 0, 0, 0, False)[0] == 5
    assert builder.impact(0, 3, 0, 0, False)[0] == 4
    assert builder.impact(0, 0, 5, 0, False)[0] == 3
    assert builder.impact(0, 0, 5, 0, True)[0] == 4, "a public asset is one point worse, not two"
    assert builder.impact(0, 0, 0, 0, False)[0] == 1


def test_the_review_window_follows_the_score_band():
    assert builder.review_window(12)[0] == 30
    assert builder.review_window(9)[0] == 90
    assert builder.review_window(4)[0] == 180


def test_the_risk_reference_is_stable_and_asset_specific():
    a = builder.risk_ref("vulnerability", "gds/neo4j-patched:local")
    b = builder.risk_ref("vulnerability", "gds/neo4j-patched:local")
    c = builder.risk_ref("vulnerability", "gds/qdrant-patched:local")
    assert a == b, "the same risk must keep its reference across runs"
    assert a != c
    assert a.startswith("RR-")


def test_a_derived_row_states_its_evidence_and_leaves_the_decision_alone():
    row = builder.build_row(
        "vulnerability", "security_findings", "https://api.example.com",
        {"max_cvss": 9.8, "max_epss": 0.013, "kev": 0, "crit": 0, "high": 0, "med": 11, "low": 0, "info": 0},
        ["sf:1", "sf:2"], "owner@example.com", date(2026, 11, 30))
    assert row["lik"] == 3 and row["imp"] == 4 and row["score"] == 12
    assert row["review"] == date(2026, 12, 30)
    assert "EPSS reaches 0.013" in row["why"]
    assert "public URL" in row["why"]
    assert "deliberately left undecided" in row["why"]
    assert "treatment" not in row, "the builder must not choose a treatment"


def test_a_rescore_cannot_overwrite_a_management_decision():
    """treatment, treatment_plan and owner_email are written on insert only."""
    src = BUILDER.read_text()
    block = src.split("ON CONFLICT (tenant_id, risk_ref) DO UPDATE SET")[1].split('"""')[0]
    for column in ("treatment", "treatment_plan", "owner_email"):
        assert column not in block, f"{column} is rewritten by a re-score, which would erase a human decision"


# ---------------------------------------------------------------- the register control
def test_the_register_fails_when_it_holds_nothing():
    assert mod.chk_risk_register(row="0|0|0|0|0|0|0|0|0|0|0|0|0|0")["verdict"] == "fail"


def test_the_register_fails_on_a_missing_owner_rationale_or_review():
    healthy = "47|0|0|0|618|47|0|0|0|0|0|1|615|3"
    assert mod.chk_risk_register(row=healthy)["verdict"] == "pass"
    assert mod.chk_risk_register(row="47|1|0|0|618|47|0|0|0|0|0|1|615|3")["verdict"] == "fail"
    assert mod.chk_risk_register(row="47|0|2|0|618|47|0|0|0|0|0|1|615|3")["verdict"] == "fail"
    assert mod.chk_risk_register(row="47|0|0|3|618|47|0|0|0|0|0|1|615|3")["verdict"] == "fail"


def test_the_register_fails_when_it_does_not_reconcile_with_the_estate():
    """A register that carries fewer findings than exist is a register with holes in it."""
    r = mod.chk_risk_register(row="47|0|0|0|600|47|0|0|0|0|0|1|615|3")
    assert r["verdict"] == "fail"
    assert "reconcile" in r["detail"]


def test_the_register_fails_when_it_has_not_been_rescored():
    r = mod.chk_risk_register(row="47|0|0|0|618|47|0|0|0|0|0|96|615|3")
    assert r["verdict"] == "fail"
    assert "re-scored" in r["detail"]


def test_undecided_treatments_are_reported_without_failing():
    """An open risk awaiting a decision is what a register is for; the platform does not decide."""
    r = mod.chk_risk_register(row="47|0|0|0|618|47|0|0|0|0|0|1|615|3")
    assert r["verdict"] == "pass"
    assert r["observed"]["awaiting_treatment_decision"] == 47


# ---------------------------------------------------------------- the framework control
def test_the_framework_fails_without_the_document(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "_policy_repo", lambda: tmp_path)
    assert mod.chk_risk_framework(row="47")["verdict"] == "fail"


def test_the_framework_fails_when_it_covers_two_objectives_or_three_treatments(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "_policy_repo", lambda: tmp_path)
    p = tmp_path / "docs/security/risk-management-framework.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    body = ("## 1. Scope\n## 2. Method\n## 3. Appetite and tolerance\n## 4. Roles\n## 5. Review cadence\n"
            "## 6. Register mechanics\n## 7. Limitations\nconfidentiality integrity mitigate accept transfer")
    p.write_text(body)
    r = mod.chk_risk_framework(row="47")
    assert r["verdict"] == "fail"
    assert "availability" not in r["observed"]["security_objectives_covered"]


def test_the_framework_fails_when_the_register_it_governs_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "_policy_repo", lambda: tmp_path)
    p = tmp_path / "docs/security/risk-management-framework.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("## 1. Scope\n## 2. Method\n## 3. Appetite and tolerance\n## 4. Roles\n## 5. Review cadence\n"
                 "## 6. Register mechanics\n## 7. Limitations\nconfidentiality integrity availability "
                 "mitigate accept transfer avoid")
    r = mod.chk_risk_framework(row="0")
    assert r["verdict"] == "fail"
    assert "governs nothing" in r["detail"]


# ---------------------------------------------------------------- the wiring
def test_the_four_risk_controls_are_wired():
    wanted = {("nis2", "Art.21.1"): "risk_framework",
              ("nis2", "Art.21.1.b"): "risk_register",
              ("nis2", "Art.21.1.c"): "risk_register",
              ("dora", "Art.6"): "risk_framework"}
    rows = {(r[0], r[1]): r for r in mod.CATALOG}
    wrong = {k: rows.get(k, [None] * 7)[4] for k, v in wanted.items() if k not in rows or rows[k][4] != v}
    assert not wrong, f"controls wired to the wrong check: {wrong}"


def test_the_builder_is_scheduled_and_installed():
    """A register that is never re-derived is a photograph, not a register."""
    cron = (ROOT / "config/cron/root.crontab").read_text()
    deploy = (ROOT / "scripts/ops/deploy.sh").read_text()
    assert "build_risk_register.py --apply" in cron
    assert "build_risk_register.py" in deploy

# ---------------------------------------------------------------- a decision must name its decider
def test_a_decided_risk_without_an_author_fails():
    """A treatment with no author is a claim, not a decision."""
    r = mod.chk_risk_register(row="47|0|0|0|618|0|0|1|0|0|0|1|615|3")
    assert r["verdict"] == "fail"
    assert "no author" in r["detail"]


def test_a_decided_risk_without_a_timestamp_or_basis_fails():
    assert mod.chk_risk_register(row="47|0|0|0|618|0|0|0|2|0|0|1|615|3")["verdict"] == "fail"
    assert mod.chk_risk_register(row="47|0|0|0|618|0|0|0|0|3|0|1|615|3")["verdict"] == "fail"


def test_a_mitigation_without_a_plan_fails():
    r = mod.chk_risk_register(row="47|0|0|0|618|0|0|0|0|0|4|1|615|3")
    assert r["verdict"] == "fail"
    assert "no treatment plan" in r["detail"]


def test_the_builder_cannot_write_a_decision_record():
    """The three decision columns belong to the person who decided, never to the daily re-score."""
    src = BUILDER.read_text()
    insert = src.split("INSERT INTO risk_register")[1].split("ON CONFLICT")[0]
    update = src.split("ON CONFLICT (tenant_id, risk_ref) DO UPDATE SET")[1].split('"""')[0]
    for column in ("treatment_decided_by", "treatment_decided_at", "treatment_basis"):
        assert column not in insert, f"{column} is written by the builder"
        assert column not in update, f"{column} is rewritten by a re-score"


# ---------------------------------------------------------------- the merge and the reconciliation
def test_two_sources_on_one_asset_merge_into_one_risk_and_lose_nothing():
    """A risk is keyed on (category, asset), so two sources on one asset collide. Measured 2 Dec 2026, letting the
    UPSERT decide lost nine findings while the register looked complete."""
    groups = {}
    builder.merge_group(
        groups, "vulnerability", "findings", "apps/api/requirements.txt",
        {"crit": 1, "high": 2, "med": 0, "low": 0, "info": 0, "kev": 1, "max_cvss": 9.8, "max_epss": None},
        ["f:a", "f:b"])
    builder.merge_group(
        groups, "vulnerability", "security_findings", "apps/api/requirements.txt",
        {"crit": 0, "high": 0, "med": 3, "low": 0, "info": 0, "kev": 0, "max_cvss": 7.5, "max_epss": 0.4},
        ["sf:c"])
    assert len(groups) == 1, "one asset is one risk"
    g = next(iter(groups.values()))
    assert g["counts"]["crit"] == 1 and g["counts"]["high"] == 2 and g["counts"]["med"] == 3
    assert g["counts"]["max_cvss"] == 9.8, "the worst CVSS survives the merge"
    assert g["counts"]["max_epss"] == 0.4, "a null EPSS must not erase a measured one"
    assert sorted(g["ids"]) == ["f:a", "f:b", "sf:c"], "no finding may be dropped by the merge"


def test_the_merge_keeps_different_assets_apart():
    empty = {"crit": 0, "high": 1, "med": 0, "low": 0, "info": 0, "kev": 0, "max_cvss": None, "max_epss": None}
    groups = {}
    builder.merge_group(groups, "vulnerability", "findings", "a.example", empty, ["f:1"])
    builder.merge_group(groups, "vulnerability", "findings", "b.example", empty, ["f:2"])
    assert len(groups) == 2


def test_the_reconciliation_compares_identities_not_totals():
    src = ASSESS.read_text()
    assert "jsonb_array_elements_text" in src, "reconciliation must compare carried ids, not a total"
    assert "findings_never_scored" in src


def test_a_finding_written_after_the_scoring_run_does_not_fail_the_control():
    """The register is a snapshot and a live pentest writes findings hourly; only an unscored finding is a hole."""
    r = mod.chk_risk_register(row="62|0|0|0|696|0|0|0|0|0|0|1|615|81")
    assert r["verdict"] == "pass", r["detail"]
    assert r["observed"]["findings_never_scored"] == 0


def test_a_hole_in_the_register_still_fails_after_the_change():
    r = mod.chk_risk_register(row="62|0|0|0|600|0|0|0|0|0|0|1|615|81")
    assert r["verdict"] == "fail"
    assert "reconcile" in r["detail"]
