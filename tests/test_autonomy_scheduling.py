"""Every autonomy caller must be SCHEDULED and must exist where cron says it is.

Twice now a layer was built, tested, committed and then never ran: run_self_initiation.py (A1) was
in no crontab at all, and learn_from_engagements.py (A4) was in no crontab and installed nowhere.
Both looked finished from the repository and were inert on the host. A test suite that only exercises
imports cannot see that, because the missing piece is not in the code - it is in the schedule.

These tests read config/cron/root.crontab as data and check it against the repository.

  POSITIVE   every python file the crontab names exists at the path it names
  POSITIVE   A1 and A4 are both scheduled
  SAFETY     each scheduled autonomy job sources /opt/.env (no env, no GDS_TENANT_ID, no work)
  SAFETY     each is under flock, because a dispatch can outlast its own interval
  SAFETY     the A4 job passes --apply and is NOT installed to /usr/local/bin (two copies of one job
             is how a fix gets deployed and the scheduled copy stays old)
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CRONTAB = ROOT / "config/cron/root.crontab"
DEPLOY = ROOT / "scripts/ops/deploy.sh"

PY_PATH = re.compile(r"(?:\./)?((?:apps/api|scripts/ops)/[\w./-]+\.py)")


def lines() -> list[str]:
    return [line for line in CRONTAB.read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")]


def jobs() -> list[str]:
    """Every scheduled command line, with cron's five time fields removed."""
    return [" ".join(line.split()[5:]) for line in lines() if len(line.split()) > 5]


def find(name: str) -> list[str]:
    return [job for job in jobs() if name in job]


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

def test_every_python_file_the_crontab_names_exists():
    missing = []
    for job in jobs():
        for match in PY_PATH.finditer(job):
            if not (ROOT / match.group(1)).exists():
                missing.append(match.group(1))
    assert not missing, f"cron names files that do not exist: {sorted(set(missing))}"


def test_a1_self_initiation_is_scheduled():
    assert find("run_self_initiation.py"), "A1 has no schedule, so it never runs"


def test_a4_learning_is_scheduled():
    assert find("learn_from_engagements.py"), "A4 has no schedule, so nothing ever learns"


# ---------------------------------------------------------------------------
# SAFETY
# ---------------------------------------------------------------------------

def test_each_autonomy_job_sources_the_environment():
    for name in ("run_self_initiation.py", "learn_from_engagements.py"):
        for job in find(name):
            assert ". /opt/.env" in job, f"{name} runs without /opt/.env, so it has no tenant or key"


def test_each_autonomy_job_holds_a_lock():
    for name in ("run_self_initiation.py", "learn_from_engagements.py"):
        for job in find(name):
            assert "flock -n" in job, f"{name} can overlap itself: a dispatch outlasts its interval"


def test_the_learning_job_persists_and_runs_from_the_repository():
    for job in find("learn_from_engagements.py"):
        assert "--apply" in job, "the learning job is a dry run, so it writes nothing and teaches nothing"
        assert "scripts/ops/learn_from_engagements.py" in job
        assert "/usr/local/bin" not in job, (
            "running the installed copy would split this job across two files - the trap where the "
            "repo copy is fixed, deployed, and the scheduled copy stays old"
        )


def test_the_learning_script_is_not_installed_to_usr_local_bin():
    """deploy.sh installs a fixed list; this job must not be in it, for the reason above."""
    assert "learn_from_engagements.py" not in DEPLOY.read_text()


def test_a_scheduled_job_never_writes_to_an_unrotated_log_directory():
    """/var/log/gds/*.log is a subdirectory logrotate covers only because it was added explicitly."""
    logrotate = (ROOT / "deploy/logrotate/gds-os").read_text()
    for job in jobs():
        for path in re.findall(r"/var/log/[\w./-]+", job):
            if path.startswith("/var/log/gds/"):
                assert "/var/log/gds/*.log" in logrotate, (
                    f"{path} is written by cron but the logrotate rule does not cover /var/log/gds/*.log"
                )
