"""The dispatch log: "Notifications Dispatched: 0" over a table of real decisions.

MEASURED 22 Dec 2026. pages/dashboards/AlertsNotificationsPage.jsx listed NotificationDispatch, an entity with
no table, and showed "No notifications dispatched" for every tenant. threat_notifications (m117) records each
threat decision: notify or not_notify, the reason, the channel, the provider message id and whether delivery
succeeded. The page was reading an imaginary log beside a real one.

WHAT THESE TESTS HOLD:
  - status is derived from the recorded outcome and never guessed: a not_notify decision is "suppressed", not
    "delivered", and a notify decision with no confirmed outcome is "pending";
  - the recipient field is a jsonb list summarised as one readable line, or null so the page can omit it;
  - a failed read is reported as "not stored", which is not the same sentence as "none configured";
  - the route is tenant-predicated and reads the table the comms layer writes.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from gds_api import notification_log_api as log  # noqa: E402

PAGE = ROOT / "apps" / "web" / "src" / "pages" / "dashboards" / "AlertsNotificationsPage.jsx"
ADAPTER = ROOT / "apps" / "web" / "src" / "api" / "base44Client.js"


def _code_only(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    source = re.sub(r"^\s*//.*$", "", source, flags=re.M)
    source = re.sub(r"^\s*#.*$", "", source, flags=re.M)
    if source.lstrip().startswith('"""'):
        _, _, rest = source.lstrip().partition('"""')
        _, _, source = rest.partition('"""')
    return source


# --- status is derived, never invented ------------------------------------------------------------------------


def test_a_delivered_notify_is_delivered():
    assert log.dispatch_status("notify", True) == "delivered"


def test_a_failed_send_is_failed():
    assert log.dispatch_status("notify", False) == "failed"


def test_a_decision_not_to_notify_is_suppressed_not_delivered():
    """The whole point of the record: the platform decided not to send. Reporting that as delivered would be a lie
    about an alert nobody received."""
    assert log.dispatch_status("not_notify", None) == "suppressed"
    assert log.dispatch_status("not_notify", True) == "suppressed"


def test_an_unconfirmed_send_is_pending():
    assert log.dispatch_status("notify", None) == "pending"


# --- the recipient list -------------------------------------------------------------------------------------


def test_one_recipient_reads_as_the_address():
    assert log.recipient_summary(["soc@example.com"]) == "soc@example.com"


def test_several_recipients_are_summarised_not_joined_into_one():
    summary = log.recipient_summary(["a@example.com", "b@example.com", "c@example.com"])
    assert summary == "a@example.com +2 more"
    assert "@" in summary and summary.count("@") == 1


def test_a_jsonb_string_is_parsed():
    assert log.recipient_summary('["ops@example.com"]') == "ops@example.com"


def test_an_empty_list_is_none_so_the_page_omits_the_line():
    assert log.recipient_summary([]) is None
    assert log.recipient_summary(None) is None
    assert log.recipient_summary("[]") is None


def test_a_row_maps_every_field_the_page_prints():
    decided = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.timezone.utc)
    delivered = dt.datetime(2026, 12, 22, 9, 1, tzinfo=dt.timezone.utc)
    row = log.dispatch_row(
        {
            "id": "11111111-1111-1111-1111-111111111111",
            "threat_ref": "T-1",
            "threat_title": "Critical RCE on the edge proxy",
            "severity": "critical",
            "affected_recipients": ["soc@example.com", "ciso@example.com"],
            "decision": "notify",
            "decision_reason": "critical severity and an active exploitation report",
            "channel": "email",
            "delivery_success": True,
            "delivered_at": delivered,
            "decided_at": decided,
        }
    )
    assert row["subject"] == "Critical RCE on the edge proxy"
    assert row["recipient"] == "soc@example.com +1 more"
    assert row["status"] == "delivered"
    assert row["sent_at"].startswith("2026-12-22T09:01")
    assert row["decision_reason"] == "critical severity and an active exploitation report"


def test_a_row_with_no_delivery_time_still_orders_by_its_decision():
    decided = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.timezone.utc)
    row = log.dispatch_row(
        {"id": "i", "decision": "not_notify", "decision_reason": "below the notify threshold",
         "affected_recipients": [], "delivery_success": None, "delivered_at": None, "decided_at": decided}
    )
    assert row["sent_at"].startswith("2026-12-22T09:00")
    assert row["status"] == "suppressed"


def test_the_route_reads_the_record_the_comms_layer_writes():
    source = _code_only((ROOT / "apps" / "api" / "gds_api" / "notification_log_api.py").read_text(encoding="utf-8"))
    assert "FROM threat_notifications" in source
    assert "WHERE tenant_id = CAST(:tenant AS uuid)" in source
    assert "ORDER BY decided_at DESC" in source


# --- absent is not empty --------------------------------------------------------------------------------------


def test_the_page_distinguishes_a_missing_store_from_an_empty_one():
    """23 Dec 2026: EscalationPolicy and NotificationPreference have no store at all and their panels were
    removed, so the only remaining distinction on this page is dispatch rows versus none."""
    page = _code_only(PAGE.read_text(encoding="utf-8"))
    assert "missing.NotificationDispatch ?" in page
    assert "EscalationPolicy" not in page, "no store exists, so nothing may be read or counted for it"
    assert "NotificationPreference" not in page, "no store exists, so nothing may be read or counted for it"
    assert "not stored on this platform" in page
    assert 'label="Notifications Dispatched"' not in page, (
        "the tile counted rows from a capped list; it now says Recent Dispatches"
    )


def test_the_entity_is_mapped_to_the_route_that_serves_it():
    adapter = _code_only(ADAPTER.read_text(encoding="utf-8"))
    assert 'NotificationDispatch: { path: "/notifications/dispatches" }' in adapter
