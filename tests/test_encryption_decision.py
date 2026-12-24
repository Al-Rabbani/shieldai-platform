"""The platform must not claim a control it does not have, nor report a permanent red row on a decision it took.

Owner decision, 24 Dec 2026: one VPS, therefore no full-disk encryption. Before it, the cryptography policy
required "LUKS2 with AES-256-XTS" as the data-at-rest control while the host that policy described could not boot
unattended because of that very control, and it had been dark since 11 Dec 2026.

Two failure modes had to be avoided, and this file pins both:
  - passing the encryption row on the strength of the decision, which would claim protection the platform lacks;
  - failing it forever on a deliberate decision, which trains everyone to ignore the register.

So the collector reports the disk state honestly, requires the compensating controls, and the policy states in
plain words that a copy of the database file taken from a powered-off disk is readable.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
POLICY = REPO / "docs" / "security" / "cryptography-policy.md"
DECISION = REPO / "docs" / "ops" / "boot-unlock-decision.md"
SOURCE = REPO / "scripts" / "ops" / "assess_compliance.py"


def compliance():
    spec = importlib.util.spec_from_file_location("gds_assess_compliance_enc", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_policy_no_longer_requires_full_disk_encryption():
    text = POLICY.read_text(encoding="utf-8")
    assert "Accepted risk, no full-disk encryption" in text
    assert "| Data at rest (disk) | LUKS2 with AES-256-XTS |" not in text, (
        "the policy requires a control the platform cannot operate: an encrypted root cannot boot unattended"
    )


def test_the_policy_states_the_risk_in_words_a_reader_cannot_miss():
    """A control row alone is not enough; the consequence has to be readable."""
    text = POLICY.read_text(encoding="utf-8")
    lowered = text.lower()
    assert "is readable" in lowered, "the policy does not say a copied database file is readable"
    assert "powered-off or snapshotted disk" in lowered
    assert "amended on 24 december 2026" in lowered, "the amendment is not dated, so it cannot be reviewed"


def test_the_decision_record_names_the_decision_not_just_the_options():
    text = DECISION.read_text(encoding="utf-8")
    assert "DECIDED 24 December 2026" in text
    assert "no full-disk encryption" in text
    assert "one VPS" in text, "the decision record does not say which owner constraint removed Tang/Clevis"


def test_the_collector_does_not_pass_on_the_decision_alone():
    """No LUKS plus a missing compensating control must fail, not pass."""
    src = SOURCE.read_text(encoding="utf-8")
    start = src.index("def chk_encryption_at_rest")
    body = src[start:src.index("def chk_mfa_enforced")]
    assert "missing.append" in body, "the collector does not require the compensating controls"
    assert "backups_encrypted" in body and "env_mode" in body
    assert "NO full-disk encryption" in body, "the collector does not report the disk state honestly"


def test_the_collector_says_the_disk_is_not_encrypted_when_it_is_not():
    module = compliance()
    result = module.chk_encryption_at_rest()
    # The sandbox has no LUKS and no encrypted-backup uploader, so the honest verdict is a failure with a reason.
    assert result["observed"]["root_luks"] in (True, False)
    if not result["observed"]["root_luks"]:
        assert "full-disk encryption" in result["detail"].lower()
        assert result["detail"] != "", "a verdict with no explanation is not evidence"


def test_an_absent_keyslot_is_not_a_failure_when_no_encrypted_volume_exists():
    """chk_key_management used to fail on slots < 1 unconditionally, which is a permanent red row after this
    decision. The absence of a disk passphrase is a consequence of the decision, not a custody failure."""
    src = SOURCE.read_text(encoding="utf-8")
    start = src.index("def chk_key_management")
    body = src[start:src.index("def chk_certificate_lifecycle")]
    assert 'devices_s == "-"' in body, "the collector does not distinguish 'no encrypted volume' from 'no keyslot'"
    assert "disk_passphrase" in body
