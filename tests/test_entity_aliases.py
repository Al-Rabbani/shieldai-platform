"""The cheap fix for a missing entity is an alias, and it is usually a lie.

42 shipped entities have no declared table. Pointing each at a table with a similar name would close
them all in one commit, and would put a page's label over another object's data. This holds the two
gates: the table must answer the fields the page reads, and it must be the same thing.

Measured 21 Dec 2026: 0 of 15 candidates pass. The most instructive is PostureAlertConfig, which
answers 100% of the fields the page reads (one boolean, is_enabled) and still must be refused, because
the page asks whether an alert fires when the POSTURE SCORE drops and drift_alert_configs configures
CONFIGURATION DRIFT alerts. Column matching alone would have shipped it.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "ops" / "project_entity_aliases.py"


def _module():
    spec = importlib.util.spec_from_file_location("project_entity_aliases", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def scored():
    module = _module()
    columns = module.declared_columns()
    return module, [module.score(name, candidate, columns) for name, candidate in module.CANDIDATES.items()]


def test_no_candidate_is_an_alias_today(scored):
    _module_, results = scored
    aliases = [r["entity"] for r in results if r["verdict"] == "alias"]
    assert aliases == [], (
        f"these entities are now served by an alias: {aliases}. That is allowed, but it has to be a "
        "deliberate decision: update this test with the evidence, not just the name.")


def test_every_candidate_states_where_its_contract_came_from(scored):
    _module_, results = scored
    for row in results:
        assert row["fields_source"], f"{row['entity']} does not say where its field list came from"
        assert row["fields_expected"] > 0, f"{row['entity']} has no fields to compare"
    # A contract read out of the page must name a page that exists, or the measurement is of a memory.
    for row in results:
        source = row["fields_source"]
        if source.startswith("page: "):
            path = REPO / "apps" / "web" / "src" / source[len("page: "):]
            assert path.exists(), f"{row['entity']} cites a page that does not exist: {path}"


def test_every_rejection_carries_a_reason(scored):
    _module_, results = scored
    for row in results:
        if row["verdict"] != "alias":
            assert row["reason"], f"{row['entity']} is rejected with no reason recorded"


def test_the_column_gate_refuses_a_table_that_answers_too_few_fields(scored):
    _module_, results = scored
    by_name = {r["entity"]: r for r in results}
    # ContainmentAction: the concept matches, the columns do not. 5 of 15.
    row = by_name["ContainmentAction"]
    assert row["verdict"] == "too_few_columns"
    assert row["coverage"] < 0.6
    assert "approved_by" in row["missing"]


def test_full_column_coverage_does_not_make_it_the_same_thing(scored):
    """The trap this test exists for: 1 of 1 fields answered, and still refused."""
    _module_, results = scored
    row = {r["entity"]: r for r in results}["PostureAlertConfig"]
    assert row["coverage"] == 1.0
    assert row["verdict"] == "different_question", "a full column match must not be enough on its own"
    assert "POSTURE SCORE" in row["reason"] and "DRIFT" in row["reason"]


def test_a_table_missing_from_the_migrations_is_reported_as_such(scored):
    """The branch is exercised directly: a candidate naming a table no migration declares.

    My first version asserted SelfHealingEvent was in this state, from a shell grep that missed
    remediation_plans because its CREATE body is tab-indented. The table exists; the guess was wrong.
    """
    module, _results = scored
    columns = module.declared_columns()
    row = module.score("NotARealEntity", {
        "table": "definitely_not_declared_anywhere",
        "why_it_looked_alike": "synthetic",
        "fields": ["a", "b"],
        "fields_source": "synthetic",
        "same_thing": True,
        "semantics": "synthetic",
    }, columns)
    assert row["table_declared"] is False
    assert row["verdict"] == "no_table"


def test_a_declared_table_that_answers_nothing_is_a_column_rejection(scored):
    _module_, results = scored
    row = {r["entity"]: r for r in results}["SelfHealingEvent"]
    assert row["table_declared"] is True, "remediation_plans is declared in migration 015"
    assert row["verdict"] == "too_few_columns"
    assert row["fields_answerable"] == 0


def test_the_semantic_flag_is_never_left_implicit(scored):
    module, _results = scored
    for name, candidate in module.CANDIDATES.items():
        assert isinstance(candidate["same_thing"], bool), f"{name} does not say whether it is the same thing"
        if candidate["same_thing"] is False:
            assert len(candidate["semantics"]) > 20, f"{name} is refused without a written reason"
