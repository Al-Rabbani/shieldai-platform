"""The P0 measurement must report the autonomy layer truthfully, and must not mislabel the stores.

Two things were wrong in scripts/ops/measure_platform.py and both made it describe the platform as
something it was not:

  1. THE TWO FINDING STORES WERE THE WRONG WAY ROUND. The uuid-keyed register (`findings`, where every
     current writer lands) was counted into variables called "legacy", printed on a line labelled
     "legacy", while the headline line labelled "findings" read security_findings. And the severity
     table was computed over security_findings alone and printed beneath an open count that combined
     BOTH stores, so the numbers under the headline did not describe the set the headline named.

  2. IT MEASURED EVERYTHING EXCEPT THE AUTONOMY LAYER. A1 and A4 can each be built, tested, committed
     and completely inert - that happened to both of them - and the one command that is supposed to say
     what the platform is doing had nothing to say about it.

  POSITIVE   the live register and the integer-keyed store are reported separately and labelled
  POSITIVE   a state file, a decision log and an advisory store are all summarised
  SAFETY     an absent file is reported as absent, never as zero - "never ran" and "nothing fired" are
             different statements
  SAFETY     an unreadable crontab reports unknown, not "not scheduled"
  SAFETY     the terminal-state list agrees with A1's, because two opinions about "still open" is how a
             headline and a trigger start disagreeing about the same estate
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/ops"))
sys.path.insert(0, str(ROOT / "apps/api"))

import measure_platform as mp  # noqa: E402
import run_self_initiation as runner  # noqa: E402

SOURCE = (ROOT / "scripts/ops/measure_platform.py").read_text()


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

def test_both_autonomy_jobs_are_scheduled_in_the_repo_crontab():
    scheduled = mp._scheduled(mp.CRONTAB)
    assert scheduled["A1_self_initiation"] is True
    assert scheduled["A4_outcome_learning"] is True


def test_a_state_file_is_summarised(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"open_critical": {
        "last_fired_iso": "2026-12-21T08:00:00+00:00",
        "last_decision": "dispatch",
        "last_observation": "6 open critical findings",
        "last_result": {"mission_id": "mission-abc", "agents": 4, "tool_calls": 12,
                        "delegations": {"delegate": "ai-threat-hunter"}},
    }}))
    report = mp.autonomy_report(state, tmp_path / "none.jsonl", tmp_path / "none.json", mp.CRONTAB)

    assert report["self_initiation"]["state_present"] is True
    row = report["self_initiation"]["conditions"][0]
    assert row["condition"] == "open_critical"
    assert row["decision"] == "dispatch"
    assert row["mission_id"] == "mission-abc"
    assert row["tool_calls"] == 12
    assert row["delegations"] == {"delegate": "ai-threat-hunter"}
    assert row["hours_ago"] is not None and row["hours_ago"] > 0


def test_a_decision_log_and_an_advisory_store_are_counted(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text('{"decision": "skip"}\n{"decision": "dispatch"}\n')
    store = tmp_path / "store.json"
    store.write_text(json.dumps({
        "api.example.com": {"adjustment": 6, "learned_at": "2026-12-20T12:00:00+00:00", "basis": "5 samples"},
        "www.example.com": {"adjustment": -3, "learned_at": "2026-12-19T12:00:00+00:00", "basis": "5 samples"},
    }))
    report = mp.autonomy_report(tmp_path / "none.json", log, store, mp.CRONTAB)

    assert report["self_initiation"]["decision_log_lines"] == 2
    assert report["learning"]["targets"] == 2
    assert report["learning"]["newest_learned"] == "2026-12-20T12:00:00+00:00"
    assert report["learning"]["basis"] == "5 samples"


# ---------------------------------------------------------------------------
# SAFETY
# ---------------------------------------------------------------------------

def test_absent_files_are_absent_not_zero(tmp_path):
    report = mp.autonomy_report(tmp_path / "none.json", tmp_path / "none.jsonl",
                                tmp_path / "none-store.json", mp.CRONTAB)
    assert report["self_initiation"]["state_present"] is False
    assert report["self_initiation"]["decision_log_lines"] is None
    assert report["learning"]["present"] is False
    assert report["learning"]["targets"] is None, "an absent store is not an empty one"

    line = mp._autonomy_line(report)
    assert "never run" in line, "a missing state file means A1 never ran, not that nothing fired"
    assert "absent" in line


def test_an_empty_store_is_empty_not_absent(tmp_path):
    store = tmp_path / "store.json"
    store.write_text("{}")
    report = mp.autonomy_report(tmp_path / "none.json", tmp_path / "none.jsonl", store, mp.CRONTAB)
    assert report["learning"]["present"] is True
    assert report["learning"]["targets"] == 0
    assert "empty" in mp._autonomy_line(report)


def test_a_run_with_no_condition_fired_says_so(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{}")
    report = mp.autonomy_report(state, tmp_path / "none.jsonl", tmp_path / "none.json", mp.CRONTAB)
    assert report["self_initiation"]["state_present"] is True
    assert report["self_initiation"]["conditions"] == []
    assert "no condition has ever fired" in mp._autonomy_line(report)


def test_an_unreadable_crontab_reports_unknown_not_unscheduled(tmp_path):
    scheduled = mp._scheduled(tmp_path / "missing.crontab")
    assert all(value is None for value in scheduled.values()), (
        "a crontab it could not read is not evidence that a job is unscheduled")
    line = mp._autonomy_line(mp.autonomy_report(tmp_path / "a", tmp_path / "b", tmp_path / "c",
                                                tmp_path / "missing.crontab"))
    assert "unknown" in line


def test_corrupt_files_do_not_raise(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{not json")
    store = tmp_path / "store.json"
    store.write_text("{also not json")
    report = mp.autonomy_report(state, tmp_path / "none.jsonl", store, mp.CRONTAB)
    assert report["self_initiation"]["conditions"] == []
    assert report["learning"]["targets"] == 0


def test_the_terminal_state_lists_agree():
    """A headline and a trigger that disagree about 'still open' describe two different estates."""
    from_a1 = {word.strip().strip("'") for word in runner.TERMINAL_STATUSES.strip("()").split(",")}
    from_measure = set(mp.TERMINAL_STATUSES)
    assert from_a1 == from_measure, (
        f"only in A1: {sorted(from_a1 - from_measure)}; only in the measurement: "
        f"{sorted(from_measure - from_a1)}")


def test_the_live_register_is_not_labelled_legacy():
    assert '"scanner_findings"' in SOURCE, "the integer-keyed store must be named after its table"
    assert "legacy_open" not in SOURCE and "legacy_total" not in SOURCE
    assert SOURCE.index('"findings": {') < SOURCE.index('"scanner_findings": {')
    assert "in the live register (findings)" in SOURCE


def test_each_store_gets_its_own_severity_table():
    assert "sev_live" in SOURCE and "sev_legacy" in SOURCE
    live_query = SOURCE.split("sev_live =", 1)[1].split("})", 1)[0]
    assert "from findings" in live_query, "the live severity table must read the live table"


def test_env_derived_argv_values_are_constrained():
    """GDS_DB and GDS_API reach a command line, so both are validated at import."""
    assert re.search(r'fullmatch\(r"\[A-Za-z0-9_\]\+", DB\)', SOURCE)
    assert re.search(r'fullmatch\(r"https\?://', SOURCE)
    assert SOURCE.count("# nosemgrep") >= 2
