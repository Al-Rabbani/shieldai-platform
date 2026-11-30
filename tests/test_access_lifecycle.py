"""The access-and-lifecycle collectors must be able to fail, and the inventories must actually be scheduled.

Each branch is the reason the control exists: a new setuid binary, an unprotected main branch, a write collaborator
nobody can name, a retired account still holding a credential.
"""
import importlib.util
import stat
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
CRON = ROOT / "config/cron/root.crontab"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assess = load(ASSESS, "assess_access_guard")


# ---------------------------------------------------------------- privileged utilities
def test_privileged_fails_when_a_setuid_binary_appears():
    result = assess.chk_privileged_utilities("30|1|0|0|2.0|1")
    assert result["verdict"] == "fail"
    assert "accepted baseline does not contain" in result["detail"]


def test_privileged_fails_on_a_nopasswd_grant():
    result = assess.chk_privileged_utilities("30|0|0|2|2.0|1")
    assert result["verdict"] == "fail"
    assert "NOPASSWD" in result["detail"]


def test_privileged_fails_when_the_inventory_is_stale():
    """A stale inventory cannot see a change, which is the whole point of taking it."""
    result = assess.chk_privileged_utilities("30|0|0|0|40.0|1")
    assert result["verdict"] == "fail"
    assert "invisible" in result["detail"]


def test_privileged_fails_without_an_accepted_baseline():
    result = assess.chk_privileged_utilities("30|0|0|0|2.0|0")
    assert result["verdict"] == "fail"
    assert "no accepted baseline" in result["detail"]


def test_privileged_passes_when_the_surface_matches_the_baseline():
    result = assess.chk_privileged_utilities("30|0|0|0|2.0|1")
    assert result["verdict"] == "pass"
    assert result["observed"]["setuid_binaries"] == 30


# ---------------------------------------------------------------- source code access
def test_source_access_fails_when_main_is_unprotected():
    result = assess.chk_source_code_access("0|0|2|1|2.0|1|0|0|1")
    assert result["verdict"] == "fail"
    assert "NOT protected" in result["detail"]


def test_source_access_fails_when_protection_still_allows_force_pushes():
    """Protected is not enough: a branch that keeps its protection flag but allows a rewrite is not protected."""
    result = assess.chk_source_code_access("1|0|2|1|2.0|1|1|0|1")
    assert result["verdict"] == "fail"
    assert "ALLOWS FORCE-PUSHES" in result["detail"]


def test_source_access_fails_when_protection_still_allows_deletion():
    result = assess.chk_source_code_access("1|0|2|1|2.0|1|0|1|1")
    assert result["verdict"] == "fail"
    assert "ALLOWS DELETION" in result["detail"]


def test_source_access_fails_when_the_detail_was_never_verified():
    """The host token cannot read the detail, so 'protected: true' alone must not pass as strong protection."""
    result = assess.chk_source_code_access("1|0|2|1|2.0|1|-1|-1|-1")
    assert result["verdict"] == "fail"
    assert "never been verified" in result["detail"]


def test_source_access_fails_when_the_detail_verification_is_stale():
    result = assess.chk_source_code_access("1|0|2|1|2.0|1|0|0|120")
    assert result["verdict"] == "fail"
    assert "120 days ago" in result["detail"]


def test_source_access_fails_on_an_unattributed_write_account():
    result = assess.chk_source_code_access("1|1|2|1|2.0|1|0|0|1")
    assert result["verdict"] == "fail"
    assert "not attributed to a known person" in result["detail"]


def test_source_access_fails_when_the_record_is_stale():
    result = assess.chk_source_code_access("1|0|2|1|40.0|1|0|0|1")
    assert result["verdict"] == "fail"


def test_source_access_is_unknown_when_github_could_not_be_asked():
    """A 403 from GitHub is not evidence of good access control."""
    result = assess.chk_source_code_access("0|0|0|0|0.0|0|0|0|1")
    assert result["verdict"] == "not_tested"


def test_source_access_passes_when_protected_verified_and_attributed():
    result = assess.chk_source_code_access("1|0|2|1|2.0|1|0|0|1")
    assert result["verdict"] == "pass"
    assert result["observed"]["allow_force_pushes"] is False
    assert result["observed"]["allow_deletions"] is False


def test_the_platform_never_removes_a_collaborator():
    """Removing an account that may be the owner's own second identity would lock him out of his repository."""
    script = (ROOT / "scripts/ops/source_code_access.py").read_text()
    assert "DELETE" not in script
    assert "--approve" in script


# ---------------------------------------------------------------- joiner / mover / leaver
def test_jml_fails_when_an_active_account_has_no_creation_record():
    result = assess.chk_joiner_mover_leaver("5|1|3|0|0")
    assert result["verdict"] == "fail"
    assert "no creation record" in result["detail"]


def test_jml_fails_when_a_retired_account_holds_a_credential():
    result = assess.chk_joiner_mover_leaver("5|0|3|2|0")
    assert result["verdict"] == "fail"
    assert "still hold a usable credential" in result["detail"]


def test_jml_fails_when_a_retirement_has_no_record():
    result = assess.chk_joiner_mover_leaver("5|0|3|0|1")
    assert result["verdict"] == "fail"
    assert "no record of why" in result["detail"]


def test_jml_passes_when_both_transitions_are_recorded():
    result = assess.chk_joiner_mover_leaver("5|0|3|0|0")
    assert result["verdict"] == "pass"
    assert result["observed"]["retired_accounts"] == 3


def test_jml_is_unknown_with_no_accounts_at_all():
    assert assess.chk_joiner_mover_leaver("0|0|0|0|0")["verdict"] == "not_tested"


# ---------------------------------------------------------------- the inventories are kept current
def test_both_inventories_are_scheduled_and_executable():
    cron = CRON.read_text()
    for script in ("privileged_utilities.py", "source_code_access.py"):
        assert script in cron, f"{script} is not scheduled, so its record would go stale and the control fail"
        mode = (ROOT / "scripts/ops" / script).stat().st_mode
        assert mode & stat.S_IXUSR, f"{script} is not executable"
