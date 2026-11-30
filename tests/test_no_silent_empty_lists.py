"""A failed fetch must not render as "no data".

Measured 30 Nov 2026: 434 pages contain `.catch(() => [])`, 927 call sites in total. Each one
turns a backend failure into an empty array, so the page shows "no findings", "no agents", "no
incidents" - indistinguishable from a genuinely clean estate. That is the same lie as a scanner that
records nothing and reports success.

This is a RATCHET, not a target. The count may only fall. It is not a demand to rewrite every call
site at once: the pattern is fine where an empty list is the honest answer (an optional enrichment
whose absence does not change the conclusion). It is wrong wherever the empty list is the conclusion.
Lower BASELINE whenever a page is fixed; never raise it to make a red build green.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PAGES = REPO / "apps" / "web" / "src" / "pages"
PATTERN = "catch(() => [])"

# Measured 30 Nov 2026. Lower this as pages are fixed.
BASELINE_SITES = 927


def test_the_silent_empty_list_count_only_falls():
    if not PAGES.is_dir():
        return
    sites = 0
    for path in PAGES.rglob("*.jsx"):
        sites += path.read_text(errors="replace").count(PATTERN)
    assert sites <= BASELINE_SITES, (
        f"silent empty-list sites grew from {BASELINE_SITES} to {sites}. A failed fetch that renders as "
        "an empty list reports a clean estate when the backend is simply unreachable."
    )


def test_the_fleet_page_reports_unavailability_rather_than_emptiness():
    src = (PAGES / "settings" / "AgentFleetPage.jsx").read_text()
    assert "setLoadError(" in src, "the fleet page must record a load failure"
    assert 'role="alert"' in src, "and show it, not just hold it in state"
    assert 'setLoadError(\'Agent telemetry is unavailable.\')' in src
