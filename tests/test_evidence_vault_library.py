"""The evidence vault, and the four columns the uploader used to write into nothing.

MEASURED 23 Dec 2026. EvidenceControlUploader wrote an EvidenceLibrary row carrying title, file_url, frameworks,
control_ids, uploaded_at and uploaded_by_name. The vault is the `evidence` table: subject_type, subject_id,
storage_key, sha256, content_type, size_bytes, created_by_user_id, created_at. None of the six columns the page
sent exists, so an "attached" document left no object the vault could verify and no activity the audit log could
show. These tests pin the rewiring to the vault's own shape.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "apps/web/src/components/compliance/EvidenceControlUploader.jsx"
ADAPTER = ROOT / "apps/web/src/api/base44Client.js"
EVIDENCE = ROOT / "apps/api/gds_api/evidence.py"
MODEL = ROOT / "apps/api/gds_api/models.py"


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_the_library_is_served_from_the_vault_and_not_from_a_table_that_does_not_exist():
    adapter = ADAPTER.read_text(encoding="utf-8")
    assert re.search(r"EvidenceLibrary:\s*\{\s*path:\s*'/evidence'", adapter), (
        "EvidenceLibrary must map to the vault route; a store route would 404 because there is no evidence_library table"
    )


def test_the_page_uploads_through_the_multipart_route_that_hashes_the_bytes():
    page = _page()
    assert "base44.evidence.upload(" in page, "the bytes must go through POST /evidence, which hashes them"
    # the two paths that wrote a row with columns the vault does not have
    assert "UploadPrivateFile" not in page
    assert "EvidenceLibrary.create" not in page


def test_the_page_reads_the_subject_back_rather_than_a_frameworks_column():
    page = _page()
    assert 'subject_type: `control:${frameworkKey}`' in page, "the framework association must be recorded where the vault keeps it"
    assert "row.frameworks" not in page, "there is no frameworks column to filter on"


def test_opening_a_document_mints_a_link_per_request():
    page = _page()
    assert "base44.evidence.download(" in page, "the list carries no URL; a link is minted per request"
    adapter = ADAPTER.read_text(encoding="utf-8")
    assert re.search(r"async download\(evidenceId\)\s*\{\s*return request\(`/evidence/\$\{encodeURIComponent", adapter)


def test_integrity_uses_the_field_the_route_actually_returns():
    page = _page()
    assert "check.intact" in page, "EvidenceIntegrityOut carries intact/verdict, not match"
    assert ".match ?" not in page and "check.match" not in page
    schema = (ROOT / "apps/api/gds_api/schemas.py").read_text(encoding="utf-8")
    block = schema.split("class EvidenceIntegrityOut")[1].split("class ")[0]
    assert "intact: bool" in block and "verdict: str" in block


def test_the_page_offers_no_delete_because_the_vault_has_no_delete_route():
    page = _page()
    assert "EvidenceLibrary.delete" not in page
    assert "no delete route" in page, "the absence must be stated where the button used to be"
    routes = EVIDENCE.read_text(encoding="utf-8")
    assert not re.search(r'@router\.delete\("/\{evidence_id\}"', routes), (
        "if a delete route is added, the page note and this guard both need revisiting"
    )


def test_a_free_text_title_is_not_offered_when_nothing_stores_it():
    page = _page()
    assert "Document title *" not in page, "the vault has no title column; a field nobody keeps is a field that lies"
    assert "setTitle" not in page
    assert "labelOf(" in page, "rows are labelled from the subject the vault recorded"


def test_every_column_the_page_sends_exists_on_the_evidence_model():
    model = MODEL.read_text(encoding="utf-8")
    block = model.split("class Evidence(Base)")[1].split("\nclass ")[0]
    columns = set(re.findall(r"^\s{4}([a-z0-9_]+):\s*Mapped", block, re.M))
    assert {"subject_type", "subject_id", "sha256", "content_type", "size_bytes", "created_at"} <= columns, columns
    page = _page()
    for column in ("title", "file_url", "frameworks", "control_ids", "uploaded_at", "uploaded_by_name"):
        assert f"{column}:" not in page.split("<form")[0].split("async function submit")[1].split("catch")[0], (
            f"the upload still sends {column}, which the evidence table does not have"
        )
