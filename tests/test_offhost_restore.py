"""Guards the off-host restore rehearsal.

An off-host upload that logs success proves bytes left the host. It does not prove those bytes can be
turned back into a database, which is the only property that matters after a total host loss. These
tests fail if the rehearsal stops exercising the parts that make it a proof rather than a copy.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DRILL = REPO / "scripts" / "ops" / "gds-offhost-restore-drill.sh"
MEASURE = REPO / "scripts" / "ops" / "measure_platform.py"
CRON = REPO / "config" / "cron" / "root.crontab"


def test_the_drill_pulls_from_off_host_not_from_the_local_disk():
    src = DRILL.read_text()
    assert "download_file" in src, "the drill must fetch the object back out of object storage"
    assert ".dump.gpg" in src, "it must restore the ENCRYPTED off-host object, not a local plaintext dump"


def test_the_drill_verifies_the_hash_recorded_at_dump_time():
    src = DRILL.read_text()
    assert "sha256sum -c" in src, "a ciphertext that decrypts to different bytes must stop the drill"


def test_the_drill_restores_into_a_scratch_database_only():
    src = DRILL.read_text()
    assert "createdb" in src and "dropdb" in src
    assert "SCRATCH=" in src, "restores must target a scratch database"
    # The live database name must never appear as a restore target.
    assert '-d gds_os "' not in src, "the drill must never restore over the live database"


def test_the_drill_is_scheduled():
    assert "gds-offhost-restore-drill" in CRON.read_text(), (
        "an unscheduled rehearsal is a one-off, and the property decays the moment nobody runs it"
    )


def test_measurement_reports_restorability_not_just_upload():
    src = MEASURE.read_text()
    assert "gds-offhost-drill.json" in src, (
        "measure_platform must report whether the off-host copy RESTORES, not merely that it uploaded"
    )
