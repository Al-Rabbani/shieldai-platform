"""Pin the pieces that decide whether a scanner is recorded as having run.

The defect these guard against is quiet: a scan that runs without stamping looks identical to one that never ran, and
a registration with no executor depresses the freshness ratio for a scan that is not supposed to happen. Neither
shows up as an error anywhere, which is why both lived for four days.

The extractor is tested behaviourally because it is a pure function. The rest are source assertions, and they are
narrow on purpose: they pin the two properties that cannot be observed without a database (the objective filters to
active rows; the runner stamps through the tested extractor) and the one that would crash a real run.
"""

from __future__ import annotations

from pathlib import Path

from gds_api.scan_schedules import schedule_name, tools_from_task_refs

ROOT = Path(__file__).resolve().parents[1]


def test_tools_are_read_from_the_fourth_field():
    refs = ["agent-1a2b3c4d-1-nmap", "agent-1a2b3c4d-2-nuclei", "agent-1a2b3c4d-3-nikto"]
    assert tools_from_task_refs(refs) == {"nmap", "nuclei", "nikto"}


def test_a_reference_that_is_not_the_expected_shape_yields_nothing():
    """A malformed reference must not become a scanner name: stamping a name with no row would INVENT a scanner."""
    refs = ["manual-run", "agent-1a2b3c4d", "agent-1a2b3c4d-1", "", None]
    assert tools_from_task_refs(refs) == set()


def test_a_step_number_is_never_mistaken_for_a_tool():
    """Off-by-one here would stamp '2' as a scanner, or miss the tool entirely."""
    assert tools_from_task_refs(["agent-deadbeef-2-sqlmap"]) == {"sqlmap"}


def test_the_same_tool_in_two_runs_is_one_tool():
    refs = ["agent-aaaaaaaa-1-nmap", "agent-bbbbbbbb-4-nmap"]
    assert tools_from_task_refs(refs) == {"nmap"}


def test_schedule_name_is_stable_and_not_doubled():
    assert schedule_name("nuclei") == "Estate sweep: nuclei"
    assert schedule_name("Estate sweep: nuclei") == "Estate sweep: nuclei"


def test_the_freshness_objective_counts_only_active_scanners():
    src = (ROOT / "apps" / "api" / "gds_api" / "slo_api.py").read_text()
    assert "WHERE status = 'active'" in src, (
        "the scanner freshness objective must exclude retired registrations, or a scanner the platform does not have "
        "holds the ratio below its target forever"
    )
    assert '"not_active": not_active' in src, (
        "a scanner that is not live must be visible in the objective detail, so the metric improves for a stated "
        "reason rather than silently"
    )
    assert "not_active_count" in src, (
        "the count has to come from the caller, which is the only place that can see the rows the query excluded"
    )


def test_the_engagement_runner_stamps_through_the_tested_extractor():
    src = (ROOT / "scripts" / "ops" / "run_scheduled_engagement.py").read_text()
    assert "tools_from_task_refs" in src, "the runner must not re-implement the task_ref parsing"
    assert "stamp_schedule" in src, "the runner must record the sweeps it satisfies"
    assert "if name not in intervals" in src, (
        "only rows that already exist may be stamped: stamp_schedule upserts, so an unknown name would create a "
        "scanner the platform never registered"
    )


def test_the_reaped_loop_does_not_index_with_bare_identifiers():
    """`item[target]` raised NameError the first time the scheduler reaped an abandoned run, which would have taken
    the whole unattended run down before it engaged anything. It never fired because nothing scheduled this script."""
    src = (ROOT / "scripts" / "ops" / "run_scheduled_engagement.py").read_text()
    assert "item[target]" not in src and "item[started_at]" not in src, (
        "the reaped loop must index with string keys, not bare names"
    )


def test_a_stamp_reactivates_the_row_it_stamps():
    """The upsert advanced last_run_at and never touched status, so a row paused while its subject was absent stayed
    paused after the subject returned: the scan ran, the row recorded it, and the objective still ignored it."""
    src = (ROOT / "apps" / "api" / "gds_api" / "scan_schedules.py").read_text()
    start = src.index("ON CONFLICT (tenant_id, name) DO UPDATE SET")
    block = src[start:start + 700]
    assert "status = 'active'" in block, (
        "the conflict branch must set status back to active: a completed run is what active means, and without this a "
        "re-paused row can never be counted again"
    )


# ---------------------------------------------------------------- approval timeliness
from datetime import datetime, timedelta, timezone  # noqa: E402

from gds_api.slo_api import approval_objective  # noqa: E402

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)


def _approval(status: str, hours_ago: float, decided_hours: float | None = None) -> dict:
    created = NOW - timedelta(hours=hours_ago)
    return {
        "status": status,
        "created_at": created,
        "decided_at": None if decided_hours is None else created + timedelta(hours=decided_hours),
    }


def test_a_cancelled_request_is_not_a_timeliness_failure():
    """A fixture withdrawn before anyone had to decide it is not an abandoned request. Measured live: 18 rows in the
    production approvals table were standing-approval proof fixtures, and 17 of them were being counted as requests
    that died undecided."""
    rows = [_approval("approved", 5, 1), _approval("cancelled", 5), _approval("cancelled", 5, 2)]
    payload = approval_objective(rows)
    assert payload["detail"]["decided"] == 1
    assert payload["detail"]["cancelled_excluded"] == 2
    assert payload["detail"]["expired_undecided"] == 0


def test_an_expired_request_still_counts_against_timeliness():
    """The basis promises this and it must not drift: the gated action never ran, which is worse than a late decision."""
    rows = [_approval("approved", 5, 1), _approval("expired", 30)]
    payload = approval_objective(rows)
    assert payload["detail"]["decided"] == 1, "an expiry is not a decision"
    assert payload["detail"]["expired_undecided"] == 1
    assert payload["detail"]["resolved"] == 2
    assert payload["actual"] == 50.0, "one of the two requests was never decided, so this cannot read 100%"


def test_a_cancelled_row_carrying_a_decided_at_is_still_excluded():
    """The exclusion must come before the decided_at check: a cancelled row can carry the decided_at of a decision
    that was then undone, and counting it would credit a decision nobody is relying on."""
    rows = [_approval("cancelled", 5, 1)]
    payload = approval_objective(rows)
    assert payload["detail"]["decided"] == 0
    assert payload["actual"] is None, "no request was resolved, so there is no ratio to report"


def test_the_slo_checker_passes_no_flag_the_raiser_rejects():
    """The SLO checker detected breaches and called the raiser with --action-url and --dedupe-by-type, neither of which
    existed. argparse exits 2 before inserting anything, so every breach since the layer went live was found and
    nobody was told. Comparing the two files is the only way to catch this without running an alert."""
    import re

    raiser = (ROOT / "scripts" / "ops" / "gds-raise-alert.py").read_text()
    checker = (ROOT / "scripts" / "ops" / "slo_check.py").read_text()

    accepted = set(re.findall(r'add_argument\("(--[a-z-]+)"', raiser))
    assert accepted, "could not read the raiser's options at all"

    # Only the argument list of the raiser invocation, not every quoted string in the file.
    start = checker.index('["sudo", "-u", "postgres"')
    end = checker.index("],", start)
    passed = set(re.findall(r'"(--[a-z-]+)"', checker[start:end]))

    unknown = sorted(passed - accepted)
    assert not unknown, (
        f"the checker passes flags the raiser rejects: {unknown}. argparse exits 2 and the alert is never raised, so "
        "the breach is detected and silently goes nowhere"
    )


def test_the_deterministic_scan_stamps_both_rows_it_measures():
    """The scan performs two register rows' work (headers and ports) and must stamp both. It stamped only its own row,
    so "Estate sweep: security_headers" read 105 hours silent while the header check ran four times a day, and the
    freshness objective - which reads the register, not the code - counted a working scanner as a dead one."""
    src = (ROOT / "apps" / "api" / "run_deterministic_scan.py").read_text()

    assert '"Deterministic estate scan (headers + ports)"' in src
    assert '"Estate sweep: security_headers"' in src, "the header check no longer stamps the row that names it"

    # The header row must report the header findings, not every finding the run produced: this row names one check.
    # The --findings argument follows the name in the command list, so read forward from it.
    # Anchor on the argument, not the first mention: the comment above the call names the row too.
    at = src.index('"--name", "Estate sweep: security_headers"')
    stamp = src[at:at + 300]
    assert "header_new" in stamp, "the security_headers row is claiming the port inventory's findings as its own"
    assert 'totals["new"]' not in stamp
