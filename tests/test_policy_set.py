"""The policy set is a control only if the documents exist, the register matches them, and the checks can fail.

Measured 30 Nov 2026, while wiring eight policy controls: two of the first measurements were wrong. A role that
grants nothing was reported as a broken role when the empty permission list is exactly what confines the reserved
assessment principal to the governed tool gateway, and the wildcard was reported as belonging to platform_owner
alone when `admin` legitimately holds it too. A check that would have pushed someone to grant permissions they
should not hold is worse than no check, so both rules are pinned here.
"""
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ops/assess_compliance.py"
REGISTER = ROOT / "config/policies/policy-register.json"

spec = importlib.util.spec_from_file_location("assess_policy_guard", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

NEW_CHECKS = ("policy_set", "acceptable_use", "policy_review_cadence", "policy_exceptions",
              "system_security_requirements", "access_control_policy", "access_granting")


# ---------------------------------------------------------------- the register itself
def test_the_register_parses_and_lists_the_policy_set():
    data = json.loads(REGISTER.read_text())
    policies = data["policies"]
    assert len(policies) >= 10, f"only {len(policies)} policies registered"
    ids = [p["id"] for p in policies]
    assert len(ids) == len(set(ids)), "duplicate policy id in the register"


def test_every_registered_document_exists_and_is_versioned():
    policies = json.loads(REGISTER.read_text())["policies"]
    missing = [p["path"] for p in policies if not (ROOT / p["path"]).exists()]
    assert not missing, f"registered documents that do not exist: {missing}"
    unversioned = []
    for p in policies:
        body = (ROOT / p["path"]).read_text()
        if "Version:" not in body:
            unversioned.append(p["path"])
    assert not unversioned, f"documents with no Version line: {unversioned}"


def test_every_registered_document_has_an_owner_and_a_future_review():
    from datetime import date
    policies = json.loads(REGISTER.read_text())["policies"]
    today = date.today()
    bad = []
    for p in policies:
        if not p.get("owner"):
            bad.append(f"{p['id']} has no owner")
        if not isinstance(p.get("review_cadence_days"), int) or p["review_cadence_days"] <= 0:
            bad.append(f"{p['id']} has no positive cadence")
        if date.fromisoformat(p["next_review"]) <= date.fromisoformat(p["last_reviewed"]):
            bad.append(f"{p['id']} next_review is not after last_reviewed")
        if date.fromisoformat(p["next_review"]) <= today:
            bad.append(f"{p['id']} is already overdue")
    assert not bad, bad


def test_the_umbrella_policy_lists_every_registered_document():
    """A document outside the policy set is a document nobody maintains."""
    policies = json.loads(REGISTER.read_text())["policies"]
    umbrella = (ROOT / "docs/security/information-security-policy.md").read_text()
    unlisted = [p["path"] for p in policies if p["path"] not in umbrella]
    assert not unlisted, f"registered but not listed in the umbrella policy: {unlisted}"


# ---------------------------------------------------------------- the checks can fail
def _repo(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "_policy_repo", lambda: tmp_path)
    return tmp_path


def _write(tmp_path, rel, body):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    return p


def test_policy_set_fails_when_the_umbrella_document_is_absent(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    r = mod.chk_policy_set()
    assert r["verdict"] == "fail"


def test_policy_set_fails_when_a_registered_document_is_missing(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    _write(tmp_path, "docs/security/information-security-policy.md",
           "\n".join(["Version:", "Owner:", "Review cadence:", "## 1. Scope", "## 2. Policy set",
                      "## 3. Roles and responsibilities", "## 4. Exceptions",
                      "## 5. Review and maintenance", "## 6. Limitations"]))
    _write(tmp_path, "config/policies/policy-register.json", json.dumps({"policies": [
        {"id": "X-1", "title": "t", "path": "docs/security/does-not-exist.md", "version": "1.0",
         "owner": "o", "last_reviewed": "2026-11-30", "next_review": "2027-05-31",
         "review_cadence_days": 182, "approval": {"approved_by": None, "approved_at": None}}]}))
    r = mod.chk_policy_set()
    assert r["verdict"] == "fail"
    assert "not on disk" in r["detail"]


def test_policy_set_fails_without_an_approval_record_and_passes_with_one(tmp_path, monkeypatch):
    """The platform must not certify the management body's approval of its own policy."""
    _repo(tmp_path, monkeypatch)
    _write(tmp_path, "docs/security/information-security-policy.md",
           "\n".join(["Version:", "Owner:", "Review cadence:", "## 1. Scope", "## 2. Policy set",
                      "## 3. Roles and responsibilities", "## 4. Exceptions",
                      "## 5. Review and maintenance", "## 6. Limitations"]))
    entry = {"id": "X-1", "title": "t", "path": "docs/security/information-security-policy.md",
             "version": "1.0", "owner": "o", "last_reviewed": "2026-11-30",
             "next_review": "2027-05-31", "review_cadence_days": 182,
             "approval": {"approved_by": None, "approved_at": None}}
    _write(tmp_path, "config/policies/policy-register.json", json.dumps({"policies": [entry]}))
    assert mod.chk_policy_set()["verdict"] == "fail"
    entry["approval"] = {"approved_by": "owner", "approved_at": "2026-11-30"}
    _write(tmp_path, "config/policies/policy-register.json", json.dumps({"policies": [entry]}))
    assert mod.chk_policy_set()["verdict"] == "pass"


def test_review_cadence_fails_on_an_overdue_policy(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    _write(tmp_path, "config/policies/policy-register.json", json.dumps({"policies": [
        {"id": "X-1", "title": "t", "path": "a.md", "version": "1.0", "owner": "o",
         "last_reviewed": "2025-01-01", "next_review": "2025-07-01", "review_cadence_days": 182}]}))
    r = mod.chk_policy_review_cadence()
    assert r["verdict"] == "fail"
    assert "past their review date" in r["detail"]


def test_system_requirements_fail_when_a_deployed_component_has_none(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    _write(tmp_path, "docs/security/system-security-requirements.md",
           "**B1 **B2 **B3 **B4 **B5 **B6 **B7\n### alpha - thing\n")
    r = mod.chk_system_security_requirements(row="alpha,beta")
    assert r["verdict"] == "fail"
    assert "beta" in r["detail"]


def test_system_requirements_pass_when_every_declared_component_is_named(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    _write(tmp_path, "docs/security/system-security-requirements.md",
           "**B1 **B2 **B3 **B4 **B5 **B6 **B7\n### alpha - thing\n### beta - other\n")
    assert mod.chk_system_security_requirements(row="alpha,beta")["verdict"] == "pass"


def test_an_active_account_in_a_role_that_grants_nothing_fails():
    """0 active without role | 1 active in an empty role | 0 mfa gap | 0 bad wildcard | 1 review | 2 active | 1 empty"""
    r = mod.chk_access_control_policy(row="0|1|0|0|1|2|1")
    assert r["verdict"] == "fail"
    assert "grants nothing" in r["detail"]


def test_a_reserved_empty_role_does_not_fail_on_its_own():
    """The assessment principal's empty permission list is the control, not a defect."""
    r = mod.chk_access_control_policy(row="0|0|0|0|1|2|1")
    assert r["verdict"] == "pass"
    assert r["observed"]["roles_granting_nothing_reserved"] == 1


def test_a_wildcard_outside_the_two_administrative_roles_fails():
    r = mod.chk_access_control_policy(row="0|0|0|1|1|2|0")
    assert r["verdict"] == "fail"
    assert "wildcard" in r["detail"]


def test_access_granting_fails_with_no_decided_approval_or_no_revocation():
    assert mod.chk_access_granting(row="0|5|0|5|5|0")["verdict"] == "fail"
    assert mod.chk_access_granting(row="77|5|0|0|5|0")["verdict"] == "fail"
    assert mod.chk_access_granting(row="77|5|1|5|5|0")["verdict"] == "fail"
    assert mod.chk_access_granting(row="77|5|0|5|5|0")["verdict"] == "pass"


def test_policy_exceptions_are_unknown_when_none_was_ever_recorded():
    """An unexercised process is not evidence; it must not be reported as a pass."""
    r = mod.chk_policy_exceptions(row="0|0|0|0|0")
    assert r["verdict"] == "not_tested"


def test_policy_exceptions_fail_when_an_exception_is_unapproved_or_overdue():
    assert mod.chk_policy_exceptions(row="5|1|0|0|0")["verdict"] == "fail"
    assert mod.chk_policy_exceptions(row="5|0|0|1|0")["verdict"] == "fail"
    assert mod.chk_policy_exceptions(row="5|0|0|0|0")["verdict"] == "pass"


# ---------------------------------------------------------------- the wiring
def test_all_seven_new_checks_are_registered_and_called():
    for key in NEW_CHECKS:
        assert key in mod.COLLECTORS, f"{key} is not registered"
    used = {row[4] for row in mod.CATALOG if row[4]}
    unused = [k for k in NEW_CHECKS if k not in used]
    assert not unused, f"registered but referenced by no control: {unused}"


def test_the_eight_policy_controls_are_wired():
    wanted = {("nis2", "Art.21.2.a.1"): "policy_set",
              ("nis2", "Art.21.2.a.4"): "acceptable_use",
              ("nis2", "Art.21.2.a.5"): "policy_review_cadence",
              ("nis2", "Art.21.2.a.6"): "policy_exceptions",
              ("nis2", "Art.21.2.a.8"): "system_security_requirements",
              ("cis_v8", "5.1"): "access_control_policy",
              ("cis_v8", "6.1"): "access_granting",
              ("iso27001", "5.15"): "access_control_policy"}
    rows = {(r[0], r[1]): r for r in mod.CATALOG}
    wrong = {k: rows.get(k, [None] * 5)[4] for k, v in wanted.items()
             if k not in rows or rows[k][4] != v}
    assert not wrong, f"controls wired to the wrong check: {wrong}"


def test_the_iso_catalogue_row_was_edited_not_the_main_one():
    """5.15 lives in catalogue_iso27001.py; a mapping written into assess_compliance.py would silently miss."""
    iso = (ROOT / "scripts/ops/catalogue_iso27001.py").read_text()
    assert '"5.15", "Access control", "access", "access_control_policy"' in iso
    assert "Not evidenced: needs a documented access control policy" not in iso


def test_no_new_check_carries_a_basis_that_denies_its_own_evidence():
    denials = ("requires", "not evidenced", "not held", "no evidence")
    bad = []
    for row in mod.CATALOG:
        if row[4] in NEW_CHECKS and isinstance(row[6], str):
            if row[6].lower().startswith(denials):
                bad.append(f"{row[0]} {row[1]}: {row[6][:60]}")
    assert not bad, bad


def test_the_policy_documents_state_their_limitations():
    """Every document that claims a control must say where the control is weak."""
    for rel in ("docs/security/information-security-policy.md",
                "docs/security/access-control-policy.md",
                "docs/security/acceptable-use-policy.md",
                "docs/security/system-security-requirements.md"):
        body = (ROOT / rel).read_text()
        assert re.search(r"## \d+\. Limitations", body), f"{rel} states no limitations"
        assert "Version:" in body and "Owner:" in body and "Review cadence:" in body, rel


def test_every_approval_record_is_traceable_to_a_person_and_a_basis():
    """An auditor cannot open a boolean. Recording an approval means naming who, when and on what words."""
    from datetime import date
    policies = json.loads(REGISTER.read_text())["policies"]
    bad = []
    for p in policies:
        a = p.get("approval") or {}
        if not a.get("approved_by"):
            bad.append(f"{p['id']} has no approver")
        if not a.get("approved_at"):
            bad.append(f"{p['id']} has no approval date")
        if len(str(a.get("basis") or "")) < 40:
            bad.append(f"{p['id']} has no substantive approval basis")
        try:
            if date.fromisoformat(str(a.get("approved_at"))) > date.today():
                bad.append(f"{p['id']} is approved in the future")
        except Exception:
            bad.append(f"{p['id']} approval date is not a date")
    assert not bad, bad


def test_the_approval_basis_does_not_claim_the_platform_approved_its_own_policy():
    """The distinction that matters: the platform records a countersignature, it does not grant one."""
    policies = json.loads(REGISTER.read_text())["policies"]
    bad = [p["id"] for p in policies
           if "recorded the approval, it did not grant it" not in str((p.get("approval") or {}).get("basis"))]
    assert not bad, f"approval basis does not distinguish recording from granting: {bad}"
