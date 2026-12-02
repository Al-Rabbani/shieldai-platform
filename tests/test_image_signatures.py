"""ID.RA-09 evidence must stay real: a signature over a digest, verified before use, with its limitation stated.

The trap this guards against is the same one that made a deletion job report success while deleting nothing: a
control that can only ever pass. Every branch below is driven from the row, so a record showing an unverified image
or a changed digest must fail offline, without docker and without cosign.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
SCRIPT = ROOT / "scripts/ops/verify_image_signatures.py"
CRON = ROOT / "config/cron/root.crontab"
DEPLOY = ROOT / "scripts/ops/deploy.sh"


def collector():
    """The collector itself, not collect(): collect() takes only a check name and would go to the database."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("ac", str(ASSESS))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.COLLECTORS["image_signatures"]


GOOD = "5|5|0|0|{ts}|True"


def _fresh(hours_ago=1):
    """A timestamp DERIVED from the clock, so a guard fails only for the reason it names."""
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


def _row(ts=None):
    """A record checked an hour ago. The date is DERIVED, never written down.

    This row previously carried a fixed 2026-12-01 timestamp while the collector fails a record older than 26
    hours, so the guard passed on the day it was written and went red the next morning: a time bomb, not a test.
    What it asserts is "a fresh record passes", and that does not depend on what day it is.
    """
    if ts is None:
        from datetime import datetime, timedelta, timezone
        ts = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    return GOOD.format(ts=ts)


def test_every_running_image_verified_passes():
    r = collector()(_row())
    assert r["verdict"] == "pass"
    assert "not publisher signatures" in r["detail"]


def test_one_unverified_image_fails():
    r = collector()(f"5|4|1|0|{_fresh()}|True")
    assert r["verdict"] == "fail"
    assert "no valid signature" in r["detail"]


def test_an_image_whose_digest_changed_fails():
    """The whole point of signing a digest: the same tag resolving to different content must not pass."""
    r = collector()(f"5|4|0|1|{_fresh()}|True")
    assert r["verdict"] == "fail"
    assert "different digest" in r["detail"]


def test_a_stale_record_fails():
    r = collector()("5|5|0|0|2026-11-01T00:00:00+00:00|True")
    assert r["verdict"] == "fail"
    assert "hours old" in r["detail"]


def test_an_unversioned_public_key_fails():
    """If the key that verifies the images is not in the repository, the verifier cannot be audited."""
    r = collector()(f"5|5|0|0|{_fresh()}|False")
    assert r["verdict"] == "fail"
    assert "not versioned" in r["detail"]


def test_a_record_covering_no_containers_is_not_evidence():
    """The platform's word for "cannot be measured" is not_tested, and an empty record must land there."""
    r = collector()(f"0|0|0|0|{_fresh()}|True")
    assert r["verdict"] == "not_tested"


def test_the_script_signs_the_digest_not_the_tag():
    src = SCRIPT.read_text()
    assert 'f"{image} {digest}"' in src, "the signed bytes must carry the digest, not only the reference"
    assert "digest changed since approval" in src, "a digest swap under the same tag must be detected"


def test_the_publisher_limitation_cannot_be_quietly_deleted():
    src = SCRIPT.read_text()
    assert "does NOT verify a signature from the image publisher" in src
    assert "Publisher" in src or "publisher" in src


def test_the_check_is_scheduled_and_installed():
    assert "verify_image_signatures.py" in DEPLOY.read_text(), "deploy must install the verifier"
    assert "verify_image_signatures.py" in CRON.read_text(), "the verification must run on a schedule"
