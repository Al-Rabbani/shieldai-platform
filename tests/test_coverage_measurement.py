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
    """23 Dec 2026: ContainmentAction (and BoardReport, ComplianceGap, ComplianceRecommendation) moved from the
    store-route bucket into the adapter's own ENTITY_ROUTES map, so they are now simply served and never reach
    the unserved buckets at all. The bucket that remains is the three entities the store route answers."""
    result = coverage.project()
    store = {row["entity"]: row for row in result["store"]}
    assert set(store) == {"IncidentTimeline", "RegulatoryNotification", "Team"}, sorted(store)
    assert store["Team"]["table"] == "teams"
    assert "via" not in store["Team"], "the store route rows carry no curated map"
    unserved = set()
    for bucket in ("store", "declared_without_tenant_id_detail", "undeclared_table_detail"):
        unserved |= {row["entity"] for row in result[bucket]}
    for served in ("ContainmentAction", "BoardReport", "ComplianceGap", "ComplianceRecommendation"):
        assert served not in unserved, f"{served} is served by a route and must not be counted unserved"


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
        '    "Team": (\n'
        '        "a_table_no_migration_declares",\n'
        '        "reason",\n'
        '    ),\n'
        '}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(coverage, "STORE_ROUTE", source)
    result = coverage.project()
    rows = {row["entity"]: row for row in result["undeclared_table_detail"]}
    assert rows["Team"]["curated_table"] == "a_table_no_migration_declares"
    store = {row["entity"] for row in result["store"]}
    assert "Team" not in store
