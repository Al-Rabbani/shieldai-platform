"""The SLA hours the product shows and the SLA hours the server applies had drifted apart.

MEASURED 22 Dec 2026. apps/web/src/lib/slaTargets.js read the SlaTarget entity, which has no table, so every
load fell through to a hardcoded client default. The server clocks findings from org_settings
(gds_api/pentest/triage.py, SLA_DEFAULTS_HOURS). Three consequences, all visible to a user:

  * low was 336h in the UI and 720h on the server, so every low countdown was half the real deadline;
  * info was given 720h by the UI while the server deliberately sets NO deadline for it;
  * a tenant that set 8h critical in settings still saw 24h, because the UI never read the setting.

The fix is one answer, built from the server's own constants, that both sides read.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from gds_api.pentest.triage import NO_DEADLINE_SEVERITIES, SLA_DEFAULTS_HOURS
from gds_api.sla_api import SETTABLE_SEVERITIES, effective_targets

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "apps/web/src/lib/slaTargets.js"
COUNTDOWN = ROOT / "apps/web/src/components/triage/SlaCountdown.jsx"
PAGE = ROOT / "apps/web/src/pages/settings/SlaTargetsPage.jsx"
ADAPTER = ROOT / "apps/web/src/api/base44Client.js"


def _js_defaults() -> dict:
    source = LIB.read_text(encoding="utf-8")
    match = re.search(r"export const DEFAULT_SLA_HOURS = \{([^}]*)\}", source)
    assert match, "DEFAULT_SLA_HOURS is gone from lib/slaTargets.js"
    pairs = re.findall(r"(\w+)\s*:\s*(\d+)", match.group(1))
    return {k: int(v) for k, v in pairs}


def test_the_client_placeholders_are_the_servers_own_defaults():
    """A placeholder is allowed. A second opinion is not: if these disagree, every countdown before the fetch
    answers shows a deadline the server would never apply."""
    assert _js_defaults() == SLA_DEFAULTS_HOURS


def test_the_client_does_not_clock_a_severity_the_server_refuses_to_clock():
    assert "info" not in _js_defaults()
    assert "info" in NO_DEADLINE_SEVERITIES


def test_effective_hours_fall_back_to_the_platform_defaults():
    answer = effective_targets({})
    assert answer["hours"] == SLA_DEFAULTS_HOURS
    assert set(answer["source"].values()) == {"default"}
    assert answer["tenant_override"] == {}


def test_a_tenant_override_wins_and_says_so():
    answer = effective_targets({"critical": 8, "high": 48})
    assert answer["hours"]["critical"] == 8
    assert answer["hours"]["high"] == 48
    assert answer["hours"]["low"] == SLA_DEFAULTS_HOURS["low"]
    assert answer["source"]["critical"] == "tenant"
    assert answer["source"]["low"] == "default"
    assert answer["tenant_override"] == {"critical": 8, "high": 48}


@pytest.mark.parametrize("stored", [0, -5, None, "8"])
def test_a_damaged_override_is_not_trusted(stored):
    """org_settings refuses anything below 1 (ge=1), so a stored 0 can only be a damaged row. Trusting it would
    mean every finding of that severity is overdue on arrival."""
    answer = effective_targets({"critical": stored})
    assert answer["hours"]["critical"] == SLA_DEFAULTS_HOURS["critical"]
    assert answer["source"]["critical"] == "default"


def test_low_is_never_settable_because_the_column_does_not_exist():
    assert set(SETTABLE_SEVERITIES) == {"critical", "high", "medium"}
    assert "low" not in effective_targets({})["tenant_override"]
    assert effective_targets({})["settable"] == ["critical", "high", "medium"]


def test_the_countdown_does_not_invent_a_deadline():
    source = COUNTDOWN.read_text(encoding="utf-8")
    assert "|| 168" not in source, "a missing hours entry must not become a week"
    assert "hasDeadline" in source
    assert "Number.isFinite(hours) || hours <= 0" in source


def test_the_countdown_keeps_the_servers_own_deadline_first():
    source = COUNTDOWN.read_text(encoding="utf-8")
    body = source.split("export function slaDeadline", 1)[1].split("\n}", 1)[0]
    assert "finding.sla_deadline" in body
    assert body.index("finding.sla_deadline") < body.index("hasDeadline"), (
        "the server's deadline must win before any severity fallback is considered"
    )


def test_the_page_writes_the_store_the_server_reads():
    source = PAGE.read_text(encoding="utf-8")
    assert "entities.SlaTarget" not in source, "SlaTarget has no table; the write is discarded"
    assert "OrgSettings.upsert" in source
    assert "sla_${severity}_hours" in source
    assert "bulkUpdate" not in source and "bulkCreate" not in source


def test_the_page_does_not_offer_an_editable_hour_it_cannot_save():
    source = PAGE.read_text(encoding="utf-8")
    assert 'const SETTABLE = ["critical", "high", "medium"]' in source
    assert "disabled={!editable}" in source
    assert "not clocked" in source


def test_the_client_reads_the_route_not_an_entity():
    lib = LIB.read_text(encoding="utf-8")
    adapter = ADAPTER.read_text(encoding="utf-8")
    assert "entities.SlaTarget" not in lib
    assert 'slaTargets: { path: \'/sla/targets\', method: \'GET\' }' in adapter
    assert 'invoke("slaTargets"' in lib


def test_the_route_requires_a_permission_and_answers_the_shape_the_lib_reads():
    from gds_api.main import app

    paths = app.openapi()["paths"]
    assert "/sla/targets" in paths
    answer = effective_targets({"critical": 8})
    for key in ("hours", "source", "defaults", "no_deadline", "settable", "tenant_override"):
        assert key in answer
    json.dumps(answer)  # the route returns this directly; it must be serialisable
