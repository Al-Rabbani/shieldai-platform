"""The generic entity read serves only what it can prove, and states what it cannot (P5 / B24).

The route exists to close the 402-entity gap without writing 402 routes. That makes it the single
most dangerous read in the platform: one table name reaching SQL unvalidated would be an injection,
one table without tenant_id would be a cross-tenant read. These tests are about those two, and about
the third rule that makes the gap honest: a missing store is a 404 with a reason, never an empty list
a page could render as "0 findings, you are clean".
"""
from __future__ import annotations

import datetime
import re
import uuid

import pytest
from fastapi import HTTPException

from gds_api import entity_read_api as era


class _Result:
    def __init__(self, rows, keys=("id", "tenant_id")):
        self._rows = rows
        self._keys = list(keys)

    def fetchall(self):
        return self._rows

    def keys(self):
        return self._keys


class _Session:
    """Records every statement so the test can assert what actually reached the database."""

    def __init__(self, rows=None, stores=(), keys=("id", "tenant_id"), columns=None):
        self.statements: list[tuple[str, dict | None]] = []
        self._rows = rows or []
        self._stores = list(stores)
        self._keys = keys
        # The column lookup and the table lookup are two different questions to the same view, so the
        # stub has to answer them differently or a filter test would be measuring the wrong set.
        self._columns = set(columns) if columns is not None else {"id", "tenant_id", "status", "created_at"}

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params))
        if "information_schema.columns" in sql:
            if "table_name = :table" in sql:
                return _Result([(name,) for name in sorted(self._columns)])
            return _Result([(name,) for name in self._stores])
        return _Result(self._rows, self._keys)


class _User:
    tenant_id = uuid.UUID("11111111-1111-1111-1111-111111111111")
    user_id = uuid.UUID("22222222-2222-2222-2222-222222222222")
    email = "analyst@example.com"
    role_id = uuid.UUID("33333333-3333-3333-3333-333333333333")
    role_name = "analyst"
    permissions: list[str] = []


class _Request:
    """Just the query_params mapping the handler reads."""

    def __init__(self, params: dict | None = None):
        self.query_params = dict(params or {})


@pytest.fixture(autouse=True)
def _clear_cache():
    era.reset_store_cache()
    yield
    era.reset_store_cache()


def test_names_map_between_the_two_conventions():
    assert era.camel_to_snake("AIModel") == "ai_model"
    assert era.camel_to_snake("GlobalRiskScore") == "global_risk_score"
    assert era.camel_to_snake("SBOMRecord") == "sbom_record"
    assert era.camel_to_snake("Workflow") == "workflow"
    assert era.table_candidates("Workflow") == ["workflow", "workflows"]
    assert era.table_candidates("Category") == ["category", "categorys", "categories"]


def test_a_store_is_served_only_when_it_carries_a_tenant():
    stores = {"workflows", "users"}
    assert era.resolve_table("Workflow", stores)[0] == "workflows"
    table, reason, candidates = era.resolve_table("SomethingElse", stores)
    assert table is None
    assert reason == "no_tenant_scoped_store"
    assert candidates == ["something_else", "something_elses"]


def test_a_table_without_tenant_id_is_never_in_the_store_set():
    """The store set comes from information_schema filtered on column_name='tenant_id', so a table
    without that column cannot appear in it. Asserted on the statement, because the filtering is the
    whole safety property."""
    session = _Session(stores=["workflows"])
    import asyncio

    asyncio.run(era.tenant_stores(session))
    statement = session.statements[0][0]
    assert "information_schema.columns" in statement
    assert "column_name = 'tenant_id'" in statement
    assert "table_schema = 'public'" in statement


def test_the_read_is_parameterised_and_scoped_to_the_callers_tenant():
    import asyncio

    session = _Session(rows=[("a", str(_User.tenant_id))], stores=["workflows"])
    asyncio.run(era.read_entity("Workflow", _Request(), limit=25, current_user=_User(), db=session))
    read_statement, params = session.statements[-1]
    assert read_statement == 'SELECT * FROM "workflows" WHERE tenant_id = :tenant_id LIMIT :limit'
    assert params == {"tenant_id": str(_User.tenant_id), "limit": 25}
    # The predicate value is the caller's own tenant and nothing else. Written as a round-trip rather
    # than a string compare so a future refactor that passes a name instead of an id fails here.
    assert uuid.UUID(params["tenant_id"]) == _User.tenant_id
    assert params["tenant_id"] != str(uuid.uuid4())


def test_an_unknown_entity_is_a_stated_absence_not_an_empty_list():
    import asyncio

    session = _Session(stores=["workflows"])
    with pytest.raises(HTTPException) as caught:
        asyncio.run(era.read_entity("AttackGraph", _Request(), limit=50, current_user=_User(), db=session))
    assert caught.value.status_code == 404
    detail = caught.value.detail
    assert detail["reason"] == "no_tenant_scoped_store"
    assert "attack_graph" in detail["candidates_tried"]
    assert "tenant_id" in detail["basis"]


def test_a_hostile_entity_name_never_reaches_the_database():
    import asyncio

    for hostile in ['workflows"; DROP TABLE findings; --', "work flows", "../etc/passwd", "", "9lives"]:
        session = _Session(stores=["workflows"])
        with pytest.raises(HTTPException) as caught:
            asyncio.run(era.read_entity(hostile, _Request(), limit=50, current_user=_User(), db=session))
        assert caught.value.status_code == 404
        assert session.statements == [], f"{hostile!r} reached the database"


def test_rows_are_json_safe_and_the_response_says_where_they_came_from():
    import asyncio

    rows = [(uuid.uuid4(), str(_User.tenant_id), datetime.datetime(2026, 12, 21, 9, 0))]
    session = _Session(rows=rows, stores=["workflows"], keys=("id", "tenant_id", "created_at"))
    payload = asyncio.run(era.read_entity("Workflow", _Request(), limit=50, current_user=_User(), db=session))
    assert payload["table"] == "workflows"
    assert payload["count"] == 1
    assert payload["items"][0]["created_at"] == "2026-12-21T09:00:00"
    assert isinstance(payload["items"][0]["id"], str)
    # The route now reports the ordering it actually applied instead of claiming none was possible:
    # pages asked for the newest 50 and were shown an arbitrary 50.
    assert payload["sort_applied"] is None
    assert payload["sort_reason"] == era.SORT_NOT_REQUESTED
    assert "No ordering was requested" in payload["basis"]


def test_the_limit_cannot_exceed_the_cap():
    """The route declares le=MAX_LIMIT, so FastAPI rejects a larger value before the handler. Pinned
    here because the cap is the only thing between a page and a full-table read."""
    assert era.MAX_LIMIT == 200
    route = next(r for r in era.router.routes if getattr(r, "path", "") == "/entities/{entity_name}")
    limit_param = next(p for p in route.dependant.query_params if p.name == "limit")
    # This FastAPI version carries the bound as a metadata object rather than a .le attribute, which
    # is also what the generated OpenAPI advertises to a client.
    bounds = {type(m).__name__: getattr(m, "le", None) for m in limit_param.field_info.metadata}
    assert bounds.get("Le") == era.MAX_LIMIT


def test_the_store_cache_is_filled_once_per_process():
    import asyncio

    session = _Session(stores=["workflows", "users"])
    asyncio.run(era.tenant_stores(session))
    asyncio.run(era.tenant_stores(session))
    introspection = [s for s in session.statements if "information_schema" in s[0]]
    assert len(introspection) == 1


def test_a_filter_is_an_exact_match_on_a_column_the_table_has():
    import asyncio

    session = _Session(rows=[], stores=["workflows"])
    asyncio.run(
        era.read_entity(
            "Workflow", _Request({"status": "active"}), limit=50, current_user=_User(), db=session
        )
    )
    statement, params = session.statements[-1]
    assert statement == 'SELECT * FROM "workflows" WHERE tenant_id = :tenant_id AND "status" = :f0 LIMIT :limit'
    assert params == {"tenant_id": str(_User.tenant_id), "limit": 50, "f0": "active"}


def test_an_unknown_filter_field_is_refused_rather_than_ignored():
    """An ignored filter returns every row while the page believes it filtered, which is the same
    defect as an empty list reading as a clean result."""
    import asyncio

    session = _Session(stores=["workflows"])
    with pytest.raises(HTTPException) as caught:
        asyncio.run(
            era.read_entity("Workflow", _Request({"nonsense": "x"}), limit=50, current_user=_User(), db=session)
        )
    assert caught.value.status_code == 400
    assert caught.value.detail["reason"] == "unknown_filter_field"
    assert caught.value.detail["fields"] == ["nonsense"]


def test_a_hostile_filter_field_never_reaches_the_database():
    """The column name is checked against the introspected column set, so a name carrying SQL is not
    a column and is refused before any statement is built with it."""
    import asyncio

    session = _Session(stores=["workflows"])
    with pytest.raises(HTTPException) as caught:
        asyncio.run(
            era.read_entity(
                "Workflow", _Request({'status" = \'x\' OR 1=1 --': "y"}), limit=50, current_user=_User(), db=session
            )
        )
    assert caught.value.status_code == 400
    assert caught.value.detail["fields"] == ['status" = \'x\' OR 1=1 --']


def test_a_filter_value_is_bound_not_interpolated():
    import asyncio

    session = _Session(rows=[], stores=["workflows"])
    hostile = "' OR 1=1 --"
    asyncio.run(era.read_entity("Workflow", _Request({"status": hostile}), limit=50, current_user=_User(), db=session))
    statement, params = session.statements[-1]
    assert hostile not in statement
    assert params["f0"] == hostile


def test_columns_are_cached_per_table():
    import asyncio

    session = _Session(stores=["workflows"])
    asyncio.run(era.table_columns(session, "workflows"))
    asyncio.run(era.table_columns(session, "workflows"))
    lookups = [s for s in session.statements if "information_schema.columns" in s[0]]
    assert len(lookups) == 1
