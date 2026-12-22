"""The coverage inventory is the map the build follows, so a blind spot in it sends work at what exists.

MEASURED 22 Dec 2026: scripts/ops/project_entity_coverage.py counted ContainmentAction as having no store
because it derived table names from the entity name alone. The store route had been serving that entity from
incident_containment_actions through ENTITY_STORE_MAP, which the script never read. The figure was wrong in
the direction that wastes a build: a backlog entry for a capability that already works.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import project_entity_coverage as coverage  # noqa: E402


def test_the_curated_store_map_is_read_from_the_route_that_owns_it():
    """Not a copy of the map: the parse must see what the route would serve."""
    curated = coverage.curated_store_map()
    assert curated, "the curated map parsed to nothing"
    assert curated.get("ContainmentAction") == "incident_containment_actions"


def test_a_curated_mapping_is_reported_as_a_store_not_as_no_store():
    result = coverage.project()
    store = {row["entity"]: row for row in result["store"]}
    assert "ContainmentAction" in store, "a served entity is still counted as having no store"
    assert store["ContainmentAction"]["table"] == "incident_containment_actions"
    assert store["ContainmentAction"]["via"] == "entity_store_map"
    undeclared = {row["entity"] for row in result["undeclared_table_detail"]}
    assert "ContainmentAction" not in undeclared


def test_a_parse_that_finds_nothing_refuses_to_report(tmp_path, monkeypatch):
    """A silent empty map restores the over-count, so it must fail loudly instead."""
    empty = tmp_path / "entity_read_api.py"
    empty.write_text("ENTITY_STORE_MAP: dict[str, tuple[str, str]] = {}\n", encoding="utf-8")
    monkeypatch.setattr(coverage, "STORE_ROUTE", empty)
    try:
        coverage.curated_store_map()
    except SystemExit as exc:
        assert "zero entries" in str(exc)
    else:
        raise AssertionError("an unparseable curated map must not be reported as empty")


def test_a_mapped_table_the_migrations_do_not_declare_is_not_counted_as_served(tmp_path, monkeypatch):
    """The route trusts its map only as far as the live schema, which the offline projection cannot see,
    so it must not launder a mapping into a served claim."""
    source = tmp_path / "entity_read_api.py"
    source.write_text(
        'ENTITY_STORE_MAP: dict[str, tuple[str, str]] = {\n'
        '    "ContainmentAction": (\n'
        '        "a_table_no_migration_declares",\n'
        '        "reason",\n'
        '    ),\n'
        '}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(coverage, "STORE_ROUTE", source)
    result = coverage.project()
    rows = {row["entity"]: row for row in result["undeclared_table_detail"]}
    assert rows["ContainmentAction"]["curated_table"] == "a_table_no_migration_declares"
    store = {row["entity"] for row in result["store"]}
    assert "ContainmentAction" not in store
