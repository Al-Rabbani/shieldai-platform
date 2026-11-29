"""Guards the automatic control-evidence collection added for B40.

The assessor leaves a VERDICT on the assessment row, not retrievable evidence: nothing preserved what
was measured at the moment a control passed, so the register could assert compliance without being
able to show what it was based on. collect_control_evidence.py snapshots the measurement itself into
the shared evidence store.

These assertions protect the properties that make that evidence trustworthy and cheap:
  - it reuses the platform's one evidence writer, so it inherits the SHA-256 and the audit row
  - it is idempotent by content hash, so a daily run does not pile up near-identical objects
  - it runs AFTER the assessor, or it would snapshot the previous day's verdicts
  - it only covers controls that carry a collector, and never invents evidence for the rest
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "ops" / "collect_control_evidence.py"
CRON = REPO / "config" / "cron" / "root.crontab"


def test_it_uses_the_shared_evidence_writer():
    src = SCRIPT.read_text()
    assert "from gds_api.evidence import create_evidence" in src, (
        "control evidence must go through the one evidence writer so it gets a hash and an audit row"
    )
    assert "put_object" not in src, "it must not reimplement object storage"


def test_it_is_idempotent_by_content_hash():
    src = SCRIPT.read_text()
    assert "hashlib.sha256" in src
    assert "unchanged" in src, "a re-run must report what it skipped, not silently re-upload"


def test_it_only_covers_measured_controls():
    src = SCRIPT.read_text()
    assert "check_key IS NOT NULL" in src, (
        "controls with no collector have no observation; snapshotting them would be invented evidence"
    )
    assert "'pass', 'fail'" in src, "a failing verdict is evidence too and must be preserved"


def test_it_runs_after_the_assessor():
    cron = CRON.read_text()
    lines = [l for l in cron.splitlines() if l.strip() and not l.strip().startswith("#")]
    assess = next(l for l in lines if "assess_compliance.py" in l)
    collect = next(l for l in lines if "collect_control_evidence.py" in l)
    assert collect.split()[1] == "3" and int(collect.split()[0]) > int(assess.split()[0]), (
        "evidence collection must follow the assessment it snapshots"
    )
    assert "PYTHONPATH" in collect, "the script imports gds_api and fails without it"
