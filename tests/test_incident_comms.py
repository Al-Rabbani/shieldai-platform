"""The incident war room: a chat whose messages were discarded, now written into the hashed timeline.

MEASURED 22 Dec 2026. components/incidents/IncidentCommsPanel.jsx read and wrote `IncidentComment`, an entity with
no table, behind a `.catch(() => {})`. The panel always showed "No updates yet" and a send that failed said nothing.
It also subscribed for push updates the platform cannot deliver.

A comment is now an incident_timeline entry with entry_type='comment'. That choice is the whole point: the
timeline is FORCE RLS, append-only in practice, and every entry carries a sha256 of its own canonical content, so
the four things below have to stay true or the message is not a record.
"""
import io
import re
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
API = ROOT / "apps/api/gds_api/incident_comms_api.py"
PANEL = ROOT / "apps/web/src/components/incidents/IncidentCommsPanel.jsx"
ADAPTER = ROOT / "apps/web/src/api/base44Client.js"
CORRELATE = ROOT / "scripts/ops/correlate_findings.py"


def _api_source() -> str:
    return API.read_text(encoding="utf-8")


def _strip_sql_comments(source: str) -> str:
    return "\n".join(line for line in source.splitlines() if not line.strip().startswith("--"))


def _code_only(source: str) -> str:
    """Comments and docstrings are not code. A guard anchored on a phrase that also appears in an explanatory
    comment matches the COMMENT, which has caught this repository before."""
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    source = re.sub(r"^\s*//.*$", "", source, flags=re.M)
    source = re.sub(r'^\s*"""(.|\n)*?"""', "", source, flags=re.M)
    source = re.sub(r"^\s*#.*$", "", source, flags=re.M)
    return source


def test_a_comment_is_a_timeline_entry_not_a_second_history():
    source = _api_source()
    assert "INSERT INTO incident_timeline" in source
    assert "entry_type" in source and "'comment'::text" in source
    # A second comment table would be a history no control reads.
    assert "CREATE TABLE" not in source


def test_the_hash_expression_is_the_one_the_control_already_verifies():
    """RS.AN-07 counts timeline entries that carry no hash, and the format is fixed by the script that writes the
    existing ones. Comparing the expressions is the only offline way to catch a drifted copy."""
    api_sql = re.sub(r"\s+", " ", _api_source())
    correlate = re.sub(r"\s+", " ", CORRELATE.read_text(encoding="utf-8"))
    for fragment in (
        "encode(sha256(convert_to(concat_ws('|',",
        "n.id::text, n.incident_id::text,",
        "to_char(n.occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US')",
        "coalesce(n.actor, ''), n.description, coalesce(n.evidence_ref, '')), 'UTF8')), 'hex')",
    ):
        assert fragment in api_sql, f"hash fragment missing from the route: {fragment}"
        assert fragment in correlate, f"hash fragment missing from correlate_findings: {fragment}"


def test_the_hash_covers_the_row_the_insert_actually_stores():
    """The id and the microsecond occurred_at are generated in the CTE and hashed from that same CTE row. Hashing a
    value computed elsewhere would hash a timestamp Postgres never stored."""
    source = _strip_sql_comments(_api_source())
    assert "WITH new_entry AS (" in source
    assert "gen_random_uuid() AS id" in source
    assert "now() AS occurred_at" in source
    assert "FROM new_entry n" in source
    assert "content_hash, hashed_at, created_at" in source


def test_the_author_is_the_session_never_the_body():
    source = _code_only(_api_source())
    assert "author_name" not in source, "a client-supplied author would let an entry name someone else"
    assert "getattr(current_user, \"email\"" in source
    insert_call = source.split("_INSERT_SQL,", 1)[1]
    assert '"actor": actor' in insert_call


def test_an_empty_message_is_refused_because_whitespace_is_not_a_statement():
    import importlib.util

    spec = importlib.util.spec_from_file_location("incident_comms_api", API)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    for blank in ("", "   ", "\n\t "):
        with pytest.raises(ValueError) as exc:
            module.clean_message(blank)
        assert str(exc.value) == "message_is_empty"
    with pytest.raises(ValueError) as exc:
        module.clean_message("x" * (module.MAX_MESSAGE_CHARS + 1))
    assert str(exc.value) == "message_too_long"
    assert module.clean_message("  containment applied  ") == "containment applied"


def test_reads_are_tenant_predicated_and_comments_only():
    source = re.sub(r"\s+", " ", _api_source())
    list_sql = source.split("_LIST_SQL = text(", 1)[1].split("_INCIDENT_EXISTS_SQL", 1)[0]
    assert "tenant_id = CAST(:tenant_id AS uuid)" in list_sql
    assert "incident_id = CAST(:incident_id AS uuid)" in list_sql
    assert "entry_type = 'comment'" in list_sql
    assert "ORDER BY occurred_at ASC" in list_sql


def test_a_missing_incident_is_named_not_a_500():
    source = _api_source()
    assert "incident_not_found" in source
    assert "SELECT 1 FROM incidents WHERE id = CAST(:incident_id AS uuid)" in re.sub(r"\s+", " ", source)


def test_both_routes_are_permission_gated():
    source = _api_source()
    assert 'require_permission("incidents:read")' in source
    assert 'require_permission("incidents:write")' in source


def test_the_panel_no_longer_pretends_to_be_live_and_keeps_a_failed_message():
    panel = _code_only(PANEL.read_text(encoding="utf-8"))
    assert "IncidentComment" not in panel
    assert "subscribe(" not in panel
    assert "base44.incidentComms.list" in panel and "base44.incidentComms.post" in panel
    assert "no live push" in panel
    # A failed send must not clear the box: the responder would lose what they wrote.
    send_block = panel.split("async function send", 1)[1]
    assert "setText(\"\")" in send_block
    assert send_block.index("setError") < send_block.index("setText(\"\")"), "the message is cleared before the failure is known"


def test_the_adapter_carries_the_namespace():
    adapter = ADAPTER.read_text(encoding="utf-8")
    assert "incidentComms: {" in adapter
    assert "/incidents/${encodeURIComponent(incidentId)}/comments" in adapter
