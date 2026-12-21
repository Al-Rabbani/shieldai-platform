"""No frontend module may be unreachable from the entry point.

On 21 December 2026, 908 of the 1,263 modules under apps/web/src were unreachable: 684 of 784 page
files, none of them imported by anything the router loads. They still counted in every coverage
figure and still read entities through the adapter, so the product looked 464 entities wide while
the reachable surface read 96. They were quarantined to apps/web/quarantine/ with a manifest.

These tests keep it that way in both directions: dead code cannot come back into src/, and the
quarantine cannot silently lose a file.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
QUARANTINE = REPO / "apps" / "web" / "quarantine"
MANIFEST = QUARANTINE / "MANIFEST.json"
SCRIPT = REPO / "scripts" / "ops" / "measure_page_reachability.py"


def _measured() -> dict:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--json"],
        capture_output=True,
        text=True,
        check=True,
        cwd=REPO,
    )
    return json.loads(result.stdout)


def test_every_module_under_src_is_reachable_from_the_entry_point():
    fresh = _measured()
    assert fresh["unreachable"] == 0, (
        f"{fresh['unreachable']} module(s) under src/ cannot be reached from the entry point: "
        f"{fresh['unreachable_page_files'][:10]}. Import them from App.jsx or move them to "
        "apps/web/quarantine/ with the reason."
    )
    assert fresh["reachable"] == fresh["modules"]
    assert fresh["pages_unreachable"] == 0


def test_the_entry_point_still_reaches_the_app():
    """A guard that passes because the graph is empty is not a guard."""
    fresh = _measured()
    assert fresh["pages_reachable"] >= 90, fresh["pages_reachable"]
    assert fresh["modules"] > 300, fresh["modules"]


def test_no_unmapped_entity_is_referenced_only_by_unreachable_files():
    """The point of the quarantine: the shipped surface's entity count is the real one."""
    fresh = _measured()
    assert fresh["unmapped_entities_referenced_only_by_unreachable_files"] == []


def test_the_quarantine_manifest_matches_the_files_on_disk():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    listed = set(manifest["files"])
    on_disk = {
        str(path.relative_to(QUARANTINE))
        for path in QUARANTINE.rglob("*")
        if path.is_file() and path.name not in {"README.md", "MANIFEST.json"}
    }
    assert listed == on_disk, (
        f"missing from disk: {sorted(listed - on_disk)[:5]}; unlisted on disk: "
        f"{sorted(on_disk - listed)[:5]}"
    )
    assert len(listed) == 908, len(listed)


def test_a_quarantined_file_is_not_also_under_src():
    """A file in both places is a file that can drift in two directions at once."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    src = REPO / "apps" / "web" / "src"
    duplicated = [name for name in manifest["files"] if (src / name).exists()]
    assert duplicated == [], duplicated[:5]
