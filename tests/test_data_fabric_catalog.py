"""The data catalog that was always there, and the register form that never worked.

MEASURED 23 Dec 2026. DataFabricPage reported "No catalogs configured" and its banner claimed no catalog table
exists. data_inventory holds one row per public table with the class a deterministic rule derived, the rationale
and the signals that matched it (scripts/ops/classify_data.py). GET /data-fabric/inventory serves it.

WHAT THESE TESTS HOLD:
  - a catalog row reports the classifier's own vocabulary and its rationale, and the fields the page used to
    print (dataset_count, source_count, owner) are null rather than invented counts;
  - the three genuinely absent stores stay absent, and are reported as "not stored" instead of "none";
  - the Register Source form is gone: it posted to a function that cannot run on this host and the rejection was
    never caught, so it did nothing and said nothing.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from fastapi import HTTPException  # noqa: E402

from gds_api import data_fabric_api as api  # noqa: E402

PAGE = ROOT / "apps" / "web" / "src" / "pages" / "datafabric" / "DataFabricPage.jsx"
ADAPTER = ROOT / "apps" / "web" / "src" / "api" / "base44Client.js"
CLASSIFIER = ROOT / "scripts" / "ops" / "classify_data.py"


def _row(**overrides):
    row = {
        "id": "66666666-6666-6666-6666-666666666666",
        "table_name": "api_keys",
        "classification": "restricted",
        "rationale": "credential material or personal data: a leak here is an incident (signals: api_key)",
        "row_count": 4,
        "column_count": 9,
        "matched_signals": ["api_key"],
        "classified_at": dt.datetime(2026, 12, 22, 21, 0, tzinfo=dt.timezone.utc),
    }
    row.update(overrides)
    return api.catalog_row(row)


def test_a_catalog_row_carries_the_class_and_the_reason_for_it():
    row = _row()
    assert row["name"] == "api_keys" and row["table_name"] == "api_keys"
    assert row["classification"] == "restricted"
    assert "credential material" in row["rationale"]
    assert row["matched_signals"] == ["api_key"]
    assert (row["row_count"], row["column_count"]) == (4, 9)


def test_the_old_container_fields_are_null_not_zero():
    """dataset_count/source_count/owner were the page's vocabulary for a catalog it never had."""
    row = _row()
    assert row["dataset_count"] is None
    assert row["source_count"] is None
    assert row["owner"] is None


def test_the_classes_match_the_classifier_that_writes_them():
    source = CLASSIFIER.read_text(encoding="utf-8")
    for name in ("restricted", "regulated", "confidential", "internal"):
        assert f'("{name}"' in source, f"{name} is a class the classifier emits"
    assert '"unclassified"' in source, "the no-rule-match class must exist too"


def test_a_missing_signal_list_is_an_empty_list_not_null():
    assert _row(matched_signals=None)["matched_signals"] == []


def test_sort_is_a_closed_map():
    assert api.order_by("-created_date") == "classified_at DESC"
    assert api.order_by(None) == api.DEFAULT_ORDER
    with pytest.raises(HTTPException) as caught:
        api.order_by("classification; DROP TABLE data_inventory")
    assert caught.value.status_code == 400


def test_the_route_reads_the_inventory_and_binds_the_tenant():
    body = (ROOT / "apps" / "api" / "gds_api" / "data_fabric_api.py").read_text(encoding="utf-8").split('"""', 2)[2]
    assert "FROM data_inventory" in body
    assert "WHERE tenant_id = CAST(:tenant AS uuid)" in body
    assert "ORDER BY {ordering}" in body


def test_the_entity_is_mapped_to_the_route_that_serves_it():
    adapter = re.sub(r"/\*.*?\*/", "", ADAPTER.read_text(encoding="utf-8"), flags=re.S)
    assert "DataCatalog: { path: '/data-fabric/inventory' }" in adapter


def test_the_register_source_form_is_gone_because_it_could_not_work():
    page = PAGE.read_text(encoding="utf-8")
    assert "gdsDataFabric" not in page, "the form posted to a function that cannot run on this host"
    assert "submitSource" not in page
    assert "Register Source" not in page
    assert "no data source, lake or quality-rule store" in page


def test_the_page_reports_absent_stores_as_absent():
    """23 Dec 2026: the three "not stored here" cards were removed rather than kept over counts that could
    only ever be zero, so the page must state the absence once, in words, and read nothing it cannot store."""
    page = PAGE.read_text(encoding="utf-8")
    for entity in ("DataSource", "DataLake", "DataQualityRule"):
        assert entity not in page, f"{entity} has no store and must not be read or named as a count"
    assert "no data source, lake or quality-rule store" in page
    assert "the class a deterministic rule derived" in page
    assert "base44.entities.DataCatalog.list" in page, "the real inventory read must be present"
