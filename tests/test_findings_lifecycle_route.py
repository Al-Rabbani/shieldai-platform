"""Guards the second finding store, which had no way out of its initial state.

Measured 30 Nov 2026: `findings` held 317 rows and every one was 'observed'. Nothing in the codebase
ever wrote that column, so a container CVE stayed in the estate permanently, and the summary counted
every row regardless of status, so the open count could only grow. Cloud posture findings live here
too, which is why a register counting only security_findings read the cloud domain clean.
"""

from pathlib import Path

API = Path(__file__).resolve().parents[1] / "apps" / "api" / "gds_api"
MODULE = (API / "container_findings_api.py").read_text()
MEASURE = (Path(__file__).resolve().parents[1] / "scripts" / "ops"
           / "measure_platform.py").read_text()


def test_a_transition_route_exists():
    assert '@router.patch("/findings/{finding_id}/status")' in MODULE, (
        "without a transition route the store can never leave 'observed'")


def test_the_route_uses_the_real_lifecycle_not_an_invented_vocabulary():
    assert "validate_finding_transition" in MODULE
    assert "FINDING_STATUSES" in MODULE


def test_the_route_is_permission_gated():
    assert 'require_permission("cloud:findings:manage")' in MODULE


def test_summary_treats_open_as_not_terminal():
    """`status = 'open'` would report zero: this lifecycle begins at 'observed'."""
    assert "status NOT IN ('closed', 'remediated', 'rejected')" in MODULE
    assert "FILTER (WHERE status = 'open')" not in MODULE


def test_measurement_counts_both_finding_stores():
    # The two stores were reported the wrong way round until 21 Dec 2026: the uuid-keyed register was
    # counted into variables called "legacy" and printed on a line labelled "legacy", while the headline
    # read security_findings. Named for the table each one reads now.
    assert '"scanner_findings"' in MEASURE and "all_open" in MEASURE
    assert "FROM findings" in MEASURE
    assert MEASURE.index('"findings": {') < MEASURE.index('"scanner_findings": {')
