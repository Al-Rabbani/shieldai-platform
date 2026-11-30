"""A collector that queries the database after being handed a row cannot run offline, and CI proved it three times.

chk_configuration_standard, chk_supplier_component_vulns and the earlier ones all took a `row` for testing and then
queried anyway, so the offline suite failed on a runner with no PostgreSQL - one test per CI run, because the job runs
with --maxfail=1. This guard makes the whole class impossible: no collector may call a database helper outside an
`if row is None:` branch (or a `row if row is not None else ...` expression).
"""
import ast
from pathlib import Path

ASSESS = Path(__file__).resolve().parents[1] / "scripts/ops/assess_compliance.py"
DB_HELPERS = {"one", "rows", "psql", "run"}


def _mentions_row(test: ast.expr) -> bool:
    return "row is None" in ast.unparse(test) or "row is not None" in ast.unparse(test)


def _unguarded_db_calls(fn: ast.FunctionDef) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []

    def walk(node: ast.AST, guarded: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If):
                if _mentions_row(child.test):
                    for stmt in child.body:
                        walk(stmt, True)
                    for stmt in child.orelse:
                        walk(stmt, guarded)
                else:
                    walk(child, guarded)
                continue
            if isinstance(child, ast.IfExp):
                if _mentions_row(child.test):
                    walk(child.body, True)
                    walk(child.orelse, True)
                else:
                    walk(child, guarded)
                continue
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
                    and child.func.id in DB_HELPERS and not guarded):
                found.append((child.lineno, ast.unparse(child)[:80]))
            walk(child, guarded)

    walk(fn, False)
    return found


def test_no_collector_queries_the_database_after_being_handed_a_row():
    tree = ast.parse(ASSESS.read_text())
    offenders = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or not node.name.startswith("chk_"):
            continue
        if not any(a.arg == "row" for a in node.args.args):
            continue
        calls = _unguarded_db_calls(node)
        if calls:
            offenders[node.name] = calls
    assert not offenders, (
        "these collectors query the database even when a row is injected, so they cannot run in the offline suite: "
        + "; ".join(f"{name} at line {calls[0][0]}" for name, calls in offenders.items())
    )


def test_the_supplier_collector_answers_entirely_from_its_row():
    """The specific collector CI caught: releases and suppliers both come from the row, so no database is touched."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("assess_supplier_guard", ASSESS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def explode(sql, default=None):
        raise AssertionError("the collector queried the database despite being given a row")

    real = module.one
    module.one = explode
    try:
        result = module.chk_supplier_component_vulns("3|3|3|26|1|1|9|7")
    finally:
        module.one = real
    assert result["verdict"] == "pass", result
    assert result["observed"]["suppliers_registered"] == 9


def test_the_supplier_collector_still_fails_when_no_supplier_holds_security_terms():
    import importlib.util
    spec = importlib.util.spec_from_file_location("assess_supplier_guard2", ASSESS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.chk_supplier_component_vulns("3|3|3|26|1|1|0|0")
    assert result["verdict"] == "fail"
    assert "security-terms reference" in result["detail"]
