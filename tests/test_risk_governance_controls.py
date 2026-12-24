"""The supplier register must answer its controls from data, and an empty register must FAIL.

These controls sat unmeasurable because no supplier record existed. Now that one does, the risk moves:
a collector that reads an empty table and says "nothing to report" would turn an absent inventory into a
clean verdict. Every test here feeds a fabricated psql result, so it proves the judgement rather than the
state of this host's database.
"""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "assess_compliance.py"


def load():
    spec = importlib.util.spec_from_file_location("ac_suppliers", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rows(*rows):
    # name|criticality|risk_tier|services|sec_terms|access|reviewed|conc_at|conc|rationale
    return "\n".join("|".join(r) for r in rows)


GOOD = ("Acme", "critical", "critical", "does a thing", "t", "t", "2026-11-01", "2026-11-01", "note", "why", "retain", "https://example.test/dpa")



def test_an_absent_methodology_is_reported_not_ready(tmp_path, monkeypatch):
    mod = load()
    r = mod.chk_risk_methodology(tmp_path / "nothing-here.md")
    assert r["verdict"] == "fail"


def test_a_stub_methodology_is_not_accepted(tmp_path, monkeypatch):
    """A file that exists but does not state the method is not a methodology."""
    mod = load()
    f = tmp_path / "risk.md"
    f.write_text("# Risk\n\nWe think about risk.\n")
    r = mod.chk_risk_methodology(f)
    assert r["verdict"] == "fail"
    assert r["observed"]["missing"]


def test_a_complete_methodology_passes(tmp_path, monkeypatch):
    mod = load()
    f = tmp_path / "risk.md"
    f.write_text("Version: 9.9\nOwner: someone\nReview cadence: yearly\n## 1. Inputs\n"
                 "## 2. Scoring a single finding\n## 3. Aggregation\n## 5. Register and review\n")
    r = mod.chk_risk_methodology(f)
    assert r["verdict"] == "pass"
    assert r["observed"]["version"] == "9.9"


def test_no_schedule_means_no_periodic_review(tmp_path, monkeypatch):
    mod = load()
    cron = tmp_path / "root.crontab"
    cron.write_text("0 * * * * something_else.py\n")
    monkeypatch.setattr(mod, "psql", lambda *a, **k: "2026-11-30T04:39:00+00:00|10|2")
    r = mod.chk_framework_review_cadence(cron)
    assert r["verdict"] == "fail"


def test_a_schedule_with_no_retained_history_does_not_prove_a_cadence(tmp_path, monkeypatch):
    """A schedule says review SHOULD happen; without history you cannot show that it did."""
    mod = load()
    cron = tmp_path / "root.crontab"
    cron.write_text("15 4 * * * python assess_compliance.py\n")
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(mod, "psql", lambda *a, **k: f"{now}|0|0")
    r = mod.chk_framework_review_cadence(cron)
    assert r["verdict"] == "fail"
    assert "history" in r["detail"].lower() or "history" in str(r["observed"]).lower()


def test_a_stale_review_fails_even_when_scheduled(tmp_path, monkeypatch):
    mod = load()
    cron = tmp_path / "root.crontab"
    cron.write_text("15 4 * * * python assess_compliance.py\n")
    monkeypatch.setattr(mod, "psql", lambda *a, **k: "2026-11-20T04:39:00+00:00|40|9")
    r = mod.chk_framework_review_cadence(cron)
    assert r["verdict"] == "fail"


def test_no_audit_record_means_the_control_fails(monkeypatch):
    mod = load()
    r = mod.chk_internal_audit("")
    assert r["verdict"] == "fail"


def test_an_audit_with_no_stated_limitations_is_refused(monkeypatch):
    """An audit written by the operator that claims no limits overstates its own independence."""
    mod = load()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    r = mod.chk_internal_audit(f"IA-1|{now}|120|240|0|90|Limited assurance")
    assert r["verdict"] == "fail"
    assert "limitation" in r["detail"].lower()


def test_an_audit_older_than_a_year_fails(monkeypatch):
    mod = load()
    r = mod.chk_internal_audit("IA-1|2024-01-01T00:00:00+00:00|120|240|80|90|Limited assurance")
    assert r["verdict"] == "fail"
    assert r["observed"]["age_days"] > 365


def test_a_complete_current_audit_passes(monkeypatch):
    mod = load()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    r = mod.chk_internal_audit(f"IA-2|{now}|120|240|80|90|Limited assurance")
    assert r["verdict"] == "pass"
    assert r["observed"]["audit_ref"] == "IA-2"


def test_no_registered_module_means_no_programme():
    mod = load()
    assert mod.chk_training_programme("")["verdict"] == "fail"


def test_a_module_covering_too_few_topics_is_refused(tmp_path):
    """A one-topic document is a briefing, not an awareness programme."""
    mod = load()
    f = tmp_path / "m.md"; f.write_text("x" * 200)
    r = mod.chk_training_programme(f"SA-9|1.0|{f}|deadbeef|1|10")
    assert r["verdict"] == "fail"
    assert "topic" in r["detail"].lower()


def test_a_registered_module_with_missing_content_is_refused(tmp_path):
    """The register must not be able to pass while the thing it points at does not exist."""
    mod = load()
    r = mod.chk_training_programme(f"SA-9|1.0|{tmp_path}/gone.md|deadbeef|4|15")
    assert r["verdict"] == "fail"
    assert "missing" in r["detail"].lower()


def test_a_module_without_a_content_hash_is_refused(tmp_path):
    mod = load()
    f = tmp_path / "m.md"; f.write_text("x" * 200)
    r = mod.chk_training_programme(f"SA-9|1.0|{f}||4|15")
    assert r["verdict"] == "fail"


def test_a_real_module_passes(tmp_path):
    mod = load()
    f = tmp_path / "m.md"; f.write_text("x" * 400)
    r = mod.chk_training_programme(f"SA-9|2.0|{f}|cafebabe|5|15")
    assert r["verdict"] == "pass"
    assert r["observed"]["topics"] == 5


def test_no_recovery_plan_fails(tmp_path):
    mod = load()
    assert mod.chk_dr_plan(tmp_path / "absent.md")["verdict"] == "fail"


def test_a_plan_missing_sections_is_refused(tmp_path):
    """A plan without restore order and completion criteria is a wish, not a plan."""
    mod = load()
    f = tmp_path / "dr.md"
    f.write_text("# DR\nVersion: 1\nOwner: me\nRTO 4h RPO 24h\n")
    r = mod.chk_dr_plan(f)
    assert r["verdict"] == "fail"
    assert r["observed"]["missing"]


def test_a_complete_plan_passes(tmp_path):
    mod = load()
    f = tmp_path / "dr.md"
    f.write_text("Version: 1\nOwner: me\nRTO 4h RPO 24h\n" + "\n".join(mod.DR_PLAN_SECTIONS) + "\n")
    assert mod.chk_dr_plan(f)["verdict"] == "pass"


def test_a_missing_rehearsal_record_fails(tmp_path):
    mod = load()
    plan = tmp_path / "dr.md"; plan.write_text("x")
    assert mod.chk_recovery_rehearsal(tmp_path / "none.json", plan)["verdict"] == "fail"


def test_a_failed_hash_verification_fails(tmp_path):
    """A restore whose hash did not match is not a rehearsal, whatever its result field says."""
    mod = load()
    rec = tmp_path / "r.json"; plan = tmp_path / "dr.md"; plan.write_text("x")
    rec.write_text('{"drilled_at":"2026-11-29T04:45:12Z","result":"pass","sha256_match":false,"table_data_entries":107}')
    r = mod.chk_recovery_rehearsal(rec, plan)
    assert r["verdict"] == "fail"


def test_a_rehearsal_restoring_too_little_fails(tmp_path):
    mod = load()
    rec = tmp_path / "r.json"; plan = tmp_path / "dr.md"; plan.write_text("x")
    rec.write_text('{"drilled_at":"2026-11-29T04:45:12Z","result":"pass","sha256_match":true,"table_data_entries":3}')
    assert mod.chk_recovery_rehearsal(rec, plan)["verdict"] == "fail"


def test_a_rehearsal_with_no_plan_behind_it_fails(tmp_path):
    mod = load()
    rec = tmp_path / "r.json"
    rec.write_text('{"drilled_at":"2026-11-29T04:45:12Z","result":"pass","sha256_match":true,"table_data_entries":107}')
    assert mod.chk_recovery_rehearsal(rec, tmp_path / "gone.md")["verdict"] == "fail"


def test_a_real_rehearsal_passes(tmp_path):
    mod = load()
    rec = tmp_path / "r.json"; plan = tmp_path / "dr.md"; plan.write_text("x")
    rec.write_text('{"drilled_at":"2026-11-29T04:45:12Z","result":"pass","sha256_match":true,"table_data_entries":107}')
    r = mod.chk_recovery_rehearsal(rec, plan)
    assert r["verdict"] == "pass"
    assert r["observed"]["tables"] == 107


def test_no_assets_fails_prioritisation():
    mod = load()
    assert mod.chk_asset_prioritisation("0|0|0")["verdict"] == "fail"


def test_partial_scoring_fails():
    """An asset with a tier but no rationale cannot be argued with, so it does not count as prioritised."""
    mod = load()
    r = mod.chk_asset_prioritisation("145|120|3")
    assert r["verdict"] == "fail"
    assert "no criticality tier" in r["detail"]


def test_one_tier_only_fails():
    """If everything is the same tier, nothing is prioritised."""
    mod = load()
    r = mod.chk_asset_prioritisation("145|145|1")
    assert r["verdict"] == "fail"
    assert "nothing is actually prioritised" in r["detail"]


def test_full_coverage_across_tiers_passes():
    mod = load()
    r = mod.chk_asset_prioritisation("145|145|3")
    assert r["verdict"] == "pass"
    assert r["observed"]["scored"] == 145


def test_investigation_with_no_record_fails():
    mod = load()
    assert mod.chk_investigation_recorded("0|0|0|0")["verdict"] == "fail"


def test_investigation_without_findings_or_completion_fails():
    mod = load()
    r = mod.chk_investigation_recorded("2|0|2|0")
    assert r["verdict"] == "fail"
    assert "findings" in r["detail"]


def test_investigation_without_a_timeline_fails():
    """An investigation with no timeline means nobody can say what was done, which is the point of the control."""
    mod = load()
    r = mod.chk_investigation_recorded("2|2|2|1")
    assert r["verdict"] == "fail"
    assert "no timeline" in r["detail"]


def test_complete_investigation_passes():
    mod = load()
    r = mod.chk_investigation_recorded("1|1|1|0")
    assert r["verdict"] == "pass"


def test_no_containment_action_fails():
    mod = load()
    assert mod.chk_containment_recorded("0|0|0")["verdict"] == "fail"


def test_containment_never_verified_fails():
    mod = load()
    r = mod.chk_containment_recorded("2|0|0")
    assert r["verdict"] == "fail"
    assert "executed and verified" in r["detail"]


def test_containment_executed_but_unverified_fails():
    mod = load()
    r = mod.chk_containment_recorded("2|1|1")
    assert r["verdict"] == "fail"
    assert "never verified" in r["detail"]


def test_verified_containment_passes():
    mod = load()
    assert mod.chk_containment_recorded("2|2|0")["verdict"] == "pass"


def test_no_data_inventory_fails():
    mod = load()
    assert mod.chk_data_inventory("118|0|0|0")["verdict"] == "fail"


def test_a_table_missing_from_the_inventory_fails():
    """A table created after the last classification run is unmeasured data, not covered data."""
    mod = load()
    r = mod.chk_data_inventory("120|118|4|1")
    assert r["verdict"] == "fail"
    assert "not inventoried" in r["detail"]


def test_classes_that_do_not_discriminate_fail():
    mod = load()
    r = mod.chk_data_inventory("118|118|2|0")
    assert r["verdict"] == "fail"
    assert "not discriminating" in r["detail"]


def test_full_inventory_passes_and_reports_the_unclassified():
    """Unclassified tables must be visible in the detail rather than quietly passing as internal."""
    mod = load()
    r = mod.chk_data_inventory("118|118|5|1")
    assert r["verdict"] == "pass"
    assert "unclassified" in r["detail"]
    assert r["observed"]["unclassified"] == 1


def test_mfa_reports_enrolment_over_active_accounts_only():
    """The detail once read "every active user (3 of 2)", an impossible ratio from counting all users."""
    mod = load()
    r = mod.chk_mfa_enforced("2|2|2")
    assert r["verdict"] == "pass"
    assert "2 of 2" in r["detail"]


def test_an_active_account_without_a_second_factor_fails():
    mod = load()
    r = mod.chk_mfa_enforced("2|3|2")
    assert r["verdict"] == "fail"
    assert "2 of 3" in r["detail"]


def test_insecure_session_cookie_fails():
    """A cookie without the Secure flag can cross plain HTTP, so the assertion leaks."""
    mod = load()
    r = mod.chk_identity_assertions("0|112|0|112|52")
    assert r["verdict"] == "fail"
    assert "WITHOUT the Secure flag" in r["detail"]


def test_a_session_with_no_expiry_fails():
    mod = load()
    r = mod.chk_identity_assertions("1|112|3|112|52")
    assert r["verdict"] == "fail"
    assert "never dies" in r["detail"]


def test_an_unhashed_refresh_token_fails():
    mod = load()
    r = mod.chk_identity_assertions("1|112|0|100|52")
    assert r["verdict"] == "fail"
    assert "not stored as a hash" in r["detail"]


def test_never_having_revoked_a_session_fails():
    mod = load()
    r = mod.chk_identity_assertions("1|112|0|112|0")
    assert r["verdict"] == "fail"
    assert "ever been revoked" in r["detail"]


def test_protected_assertions_pass():
    mod = load()
    r = mod.chk_identity_assertions("1|112|0|112|52")
    assert r["verdict"] == "pass"
    assert r["observed"]["cookie_secure"] is True


def test_capacity_fails_when_load_exceeds_cores():
    mod = load()
    r = mod.chk_capacity_headroom("4|8.5|50|40|30|100")
    assert r["verdict"] == "fail"
    assert "queueing" in r["detail"]


def test_capacity_fails_on_low_memory_disk_or_connections():
    mod = load()
    assert mod.chk_capacity_headroom("4|0.5|5|40|30|100")["verdict"] == "fail"
    assert mod.chk_capacity_headroom("4|0.5|50|10|30|100")["verdict"] == "fail"
    assert mod.chk_capacity_headroom("4|0.5|50|40|90|100")["verdict"] == "fail"


def test_capacity_passes_with_headroom():
    mod = load()
    r = mod.chk_capacity_headroom("4|0.5|50|40|30|100")
    assert r["verdict"] == "pass"


def test_config_management_requires_versioning_install_and_drift_gate():
    mod = load()
    assert mod.chk_config_managed("0|0|0")["verdict"] == "fail"
    assert mod.chk_config_managed("20|2|0")["verdict"] == "fail"
    assert mod.chk_config_managed("20|3|0")["verdict"] == "fail"
    assert mod.chk_config_managed("20|3|1")["verdict"] == "pass"


def test_tests_that_the_release_never_runs_do_not_count():
    """A test suite the deploy does not execute cannot block a bad release."""
    mod = load()
    assert mod.chk_release_testing("0|1")["verdict"] == "fail"
    r = mod.chk_release_testing("500|0")
    assert r["verdict"] == "fail"
    assert "does not run them" in r["detail"]
    assert mod.chk_release_testing("500|1")["verdict"] == "pass"


def test_supervisor_definitions_are_versioned_and_installed():
    """They carried the pooling and multiprocess-metrics settings and existed only on one disk."""
    from pathlib import Path as _P
    repo = _P(__file__).resolve().parents[1]
    confs = sorted((repo / "config/supervisor").glob("*.conf"))
    names = {c.name for c in confs}
    assert {"gds-os.conf", "gds-worker.conf", "gds-kernel.conf"} <= names, f"missing supervisor configs: {names}"
    deploy = (repo / "scripts/ops/deploy.sh").read_text()
    assert "config/supervisor" in deploy, "the release no longer installs supervisor config from the repository"
    assert "supervisorctl reread" in deploy, "installing supervisor config without a reread changes nothing"


def test_reporting_without_a_documented_procedure_fails():
    mod = load()
    r = mod.chk_regulatory_reporting("0|3|3|1|1|0|0")
    assert r["verdict"] == "fail"
    assert "rest on memory" in r["detail"]


def test_an_unassessed_critical_incident_fails():
    """An incident with no assessment is indefensible; one recorded as not reportable with a reason is."""
    mod = load()
    r = mod.chk_regulatory_reporting("1|3|2|1|1|0|0")
    assert r["verdict"] == "fail"
    assert "no reporting assessment" in r["detail"]


def test_never_having_rehearsed_the_clocks_fails():
    mod = load()
    r = mod.chk_regulatory_reporting("1|3|3|0|0|0|0")
    assert r["verdict"] == "fail"
    assert "never been rehearsed" in r["detail"]


def test_a_rehearsal_missing_a_stage_or_missing_a_deadline_fails():
    mod = load()
    assert mod.chk_regulatory_reporting("1|3|3|1|0|0|0")["verdict"] == "fail"
    late = mod.chk_regulatory_reporting("1|3|3|1|1|1|0")
    assert late["verdict"] == "fail"
    assert "outside their statutory deadline" in late["detail"]


def test_a_documented_and_rehearsed_reporting_chain_passes():
    mod = load()
    r = mod.chk_regulatory_reporting("1|3|3|1|1|0|0")
    assert r["verdict"] == "pass"
    assert r["observed"]["rehearsals"] == 1


def test_crypto_policy_requires_a_document_and_approved_algorithms():
    mod = load()
    assert mod.chk_crypto_policy("0|TLSv1.3|2|0|HS256")["verdict"] == "fail"
    weak_tls = mod.chk_crypto_policy("1|TLSv1.0|2|0|HS256")
    assert weak_tls["verdict"] == "fail" and "approved transport" in weak_tls["detail"]
    assert mod.chk_crypto_policy("1|TLSv1.3|2|1|HS256")["verdict"] == "fail"
    unsigned = mod.chk_crypto_policy("1|TLSv1.3|2|0|none")
    assert unsigned["verdict"] == "fail" and "no algorithm" in unsigned["detail"]
    assert mod.chk_crypto_policy("1|TLSv1.3|2|0|HS256")["verdict"] == "pass"


def test_key_management_measures_custody_not_intentions():
    mod = load()
    perms = mod.chk_key_management("644|1|64|1|0")
    assert perms["verdict"] == "fail" and "readable beyond root" in perms["detail"]
    # A LUKS device that exists but reports no usable keyslot cannot be opened: that is a real custody failure.
    # The row now names the device, so "0 slots on /dev/sdb2" and "no encrypted volume at all" are no longer the
    # same reading. The second is the owner's decision of 24 Dec 2026 (one VPS, no FDE) and must not be red
    # forever, which would train everyone to ignore the register.
    assert mod.chk_key_management("600|0|64|1|0|/dev/sdb2")["verdict"] == "fail"
    assert mod.chk_key_management("600|0|64|1|0|-")["verdict"] == "pass"
    assert "no encrypted volume exists" in mod.chk_key_management("600|0|64|1|0|-")["detail"]
    short = mod.chk_key_management("600|1|16|1|0")
    assert short["verdict"] == "fail" and "32-byte floor" in short["detail"]
    assert mod.chk_key_management("600|1|64|1|1")["verdict"] == "fail"
    assert mod.chk_key_management("600|1|64|1|0")["verdict"] == "pass"


def test_keyslot_count_reads_only_the_keyslots_section():
    """Counting every 'N:' line also matched Tokens and Digests and reported 3 slots on a 1-slot volume,
    which would hide a stale slot: a second passphrase that still opens the disk.

    The counting moved out of chk_key_management into luks_keyslots() on 23 Dec 2026 so the device could be
    discovered instead of guessed, and so the parser could be tested without a disk. This guard follows the
    behaviour to where it now lives - the rule is the same, and tests/test_luks_measurement.py pins the counts
    themselves (1 slot, 2 slots, empty)."""
    import inspect
    mod = load()
    src = inspect.getsource(mod.luks_keyslots)
    assert 'startswith("Keyslots:")' in src, "keyslot counting is not scoped to the Keyslots section"
    assert 'endswith(":")' in src, "keyslot counting has no section terminator"
    assert mod.luks_keyslots("Keyslots:\n  0: luks2\nTokens:\n  0: tpm2\n") == 1


def test_certificate_lifecycle_fails_before_expiry_not_after():
    mod = load()
    unreadable = mod.chk_certificate_lifecycle("-1|active")
    assert unreadable["verdict"] == "fail" and "unknown" in unreadable["detail"]
    assert mod.chk_certificate_lifecycle("7|active")["verdict"] == "fail"
    norenew = mod.chk_certificate_lifecycle("88|inactive")
    assert norenew["verdict"] == "fail" and "will not renew" in norenew["detail"]
    assert mod.chk_certificate_lifecycle("88|active")["verdict"] == "pass"


def test_withdrawn_images_cannot_be_started_and_the_resolver_refuses_unproven_closure():
    """305 open findings sat against an image that is no longer deployed. Closing them is only honest if the
    resolver proves the image is gone, so both the proof gate and the un-startable script are pinned here."""
    from pathlib import Path as _P
    repo = _P(__file__).resolve().parents[1]
    resolver = (repo / "scripts/ops/resolve_withdrawn_image_findings.py").read_text()
    assert "present_locally" in resolver and "running" in resolver, "resolver does not verify the image is gone"
    assert "REFUSED" in resolver, "resolver has no refusal path"
    assert "ALLOWED_TRANSITIONS" in resolver, "resolver flips status without honouring the lifecycle"
    services = (repo / "scripts/ops/docker_services.sh").read_text()
    assert "minio/minio@sha256" not in services, "docker_services.sh can still start the withdrawn MinIO image"


def test_sdlc_must_be_backed_by_the_gates_it_claims():
    mod = load()
    assert mod.chk_sdlc_documented("0|0|0")["verdict"] == "fail"
    thin = mod.chk_sdlc_documented("1|5|5")
    assert thin["verdict"] == "fail" and "missing" in thin["detail"]
    unenforced = mod.chk_sdlc_documented("1|7|4")
    assert unenforced["verdict"] == "fail" and "describes more than is enforced" in unenforced["detail"]
    assert mod.chk_sdlc_documented("1|7|5")["verdict"] == "pass"


def test_a_disclosure_contact_swallowed_by_the_spa_is_not_a_contact():
    """The app host answered 200 with index.html for security.txt, which looked like a published contact."""
    mod = load()
    html = mod.chk_disclosure_contact("200|text/html; charset=utf-8|1|1|1")
    assert html["verdict"] == "fail" and "SPA catch-all" in html["detail"]
    assert mod.chk_disclosure_contact("404|text/plain|1|1|0")["verdict"] == "fail"
    assert mod.chk_disclosure_contact("200|application/json|1|1|0")["verdict"] == "fail"
    assert mod.chk_disclosure_contact("200|text/plain|1|0|0")["verdict"] == "fail"
    assert mod.chk_disclosure_contact("200|text/plain; charset=utf-8|1|1|0")["verdict"] == "pass"


def test_a_stale_or_empty_sbom_fails():
    mod = load()
    assert mod.chk_sbom_inventory("0|0|0|abc")["verdict"] == "fail"
    assert mod.chk_sbom_inventory("1|0|0|abc")["verdict"] == "fail"
    stale = mod.chk_sbom_inventory("1|40|500|abc")
    assert stale["verdict"] == "fail" and "superseded" in stale["detail"]
    assert mod.chk_sbom_inventory("1|0|3142|abc1234")["verdict"] == "pass"


def test_deadlines_need_a_policy_and_are_measured_against_it():
    mod = load()
    unset = mod.chk_remediation_deadlines("0|0|0|100|0|0")
    assert unset["verdict"] == "fail" and "nobody can be measured" in unset["detail"]
    assert mod.chk_remediation_deadlines("24|72|168|100|2|0")["verdict"] == "fail"
    assert mod.chk_remediation_deadlines("24|72|168|100|0|3")["verdict"] == "fail"
    assert mod.chk_remediation_deadlines("24|72|168|100|0|0")["verdict"] == "pass"


def test_every_nginx_site_file_is_versioned_and_installed():
    """gds-api served api.globaldigitalsecurity.io while existing only on disk, because nginx serves the first
    matching server block and gds-api loads before gds-os. An unversioned config cannot be reviewed or rebuilt."""
    from pathlib import Path as _P
    repo = _P(__file__).resolve().parents[1]
    files = sorted(f.name for f in (repo / "config/nginx").glob("*") if f.is_file())
    assert "gds-os" in files and "gds-api" in files, f"nginx site files not versioned: {files}"
    deploy = (repo / "scripts/ops/deploy.sh").read_text()
    assert "for f in config/nginx/*" in deploy, "deploy does not install every nginx site file"
    assert "sites-available/gds-os" not in deploy or "for f in config/nginx/*" in deploy
    api = (repo / "config/nginx/gds-api").read_text()
    assert "security.txt" in api, "the first api:443 server block still lacks the disclosure location"
