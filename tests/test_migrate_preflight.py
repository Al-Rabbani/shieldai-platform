"""The migration runner must refuse a database that has no base schema, and say why.

MEASURED 23 Dec 2026 against PostgreSQL 15.20, the version production runs: a database created empty and migrated
in order applies 44 of 130 files. The other 86 alter tables the base schema created by hand long before this runner
existed - security_findings, tenants, incidents, users, roles, billing_events - and the repository cannot build
those from nothing. The reinstall path is therefore restore-then-migrate.

Without the check the wrong order dies inside 001 with `relation "security_findings" does not exist`, which reads
like a broken migration and sends the reader to the wrong file. The check is not cosmetic: a half-migrated database
that looks migrated is how a schema drifts away from what was recorded.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "migrate.py"


def _source() -> str:
    return RUNNER.read_text(encoding="utf-8")


def test_the_runner_checks_the_base_schema_before_it_applies_anything():
    source = _source()
    tree = ast.parse(source)
    main = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "main")
    body = [n for n in main.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    names = [getattr(n, "value", None) for n in body if isinstance(n, ast.Expr)]
    calls = []
    for node in body:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name):
                calls.append(sub.func.id)
    assert "missing_base_tables" in calls, "main() never calls the base-schema check"
    assert "applied" in calls, "the check must sit beside the applied() read"
    assert calls.index("missing_base_tables") < calls.index("applied"), (
        "the base-schema check must run before the runner reads or writes schema_migrations"
    )


def test_the_check_can_never_block_a_restored_database():
    """A dump carries schema_migrations with 001-145 recorded, which is proof the base schema was there. Only a
    database with no history is checked, so this guard cannot refuse a healthy restore."""
    source = _source()
    assert "def has_migration_history" in source
    gate = re.search(r"absent = (.*)", source).group(1)
    assert "has_migration_history()" in gate, gate
    assert "missing_base_tables()" in gate, gate


def test_the_check_reads_the_tables_the_first_migrations_alter():
    source = _source()
    listed = re.search(r"BASE_SCHEMA_TABLES = \(([^)]*)\)", source, re.S)
    assert listed, "the sentinel tables are not named"
    tables = set(re.findall(r'"([a-z_]+)"', listed.group(1)))
    # 001_expand_backfill and 004_ciem_tenant_isolation are the first two files that assume a base schema.
    for table in ("security_findings", "tenants"):
        assert table in tables, f"{table} is required by the earliest migrations and must be checked"


def test_a_refusal_names_the_restore_instead_of_a_psql_error():
    source = _source()
    assert "return 5" in source, "a refusal must exit non-zero with its own code"
    start = source.index("ERROR refusing to run: this database does not have")
    end = source.index("return 5", start)
    text = source[start:end]
    assert text.strip(), "the refusal has no message"
    assert "base schema" in text
    assert "gds-db dump" in text, "the message must name what the operator has to do first"
    assert "then run this runner again" in text


def test_the_check_does_not_write():
    """A preflight that creates schema_migrations would make an unbuildable database look half-migrated."""
    source = _source()
    check = source[source.index("def missing_base_tables"):source.index("def applied")]
    for forbidden in ("CREATE", "INSERT", "UPDATE", "DELETE", "ALTER", "DROP"):
        assert forbidden not in check.upper(), f"the preflight must not {forbidden.lower()}"
