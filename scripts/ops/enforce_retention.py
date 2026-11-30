#!/usr/bin/env python3
"""Enforce the declared retention rules and record what was deleted (ISO 27001 8.10).

A retention rule that nothing enforces is a policy, not a control. This reads the approved, active rules and deletes
only rows past their window, then records the run so the register can measure deletion rather than trust it.

Safety, in order of importance:
  * Only a table named by an APPROVED, ACTIVE rule is ever touched. An unapproved rule is skipped and counted.
  * Every table and column name is validated against information_schema before a statement is built, so a rule cannot
    become an injection point even if the table were edited by hand.
  * Identifiers must match ^[a-z_][a-z0-9_]*$ and are quoted with format(%I) semantics by validating first.
  * --dry-run counts what would go without deleting anything, and records the run as a dry run.
  * A table that does not exist, or a column that does not exist, is an ERROR recorded in the run, never a silent skip.

  python3 enforce_retention.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

TENANT = os.environ.get("GDS_TENANT_ID", "").strip()
IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def psql(sql: str, timeout: int = 600) -> str:
    """Run SQL as postgres. -f - (stdin) is required for :'var' interpolation; -c does not interpolate."""
    result = subprocess.run(
        ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAF|", "-v", "ON_ERROR_STOP=1", "-f", "-"],
        input=sql, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip()[:400])
    return result.stdout.strip()


def q(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def existing_columns() -> dict[str, set[str]]:
    out = psql("SELECT table_name || '|' || column_name FROM information_schema.columns "
               "WHERE table_schema = 'public';")
    tables: dict[str, set[str]] = {}
    for line in out.splitlines():
        if "|" in line:
            table, column = line.split("|", 1)
            tables.setdefault(table, set()).add(column)
    return tables


def load_rules() -> list[dict]:
    """Read the rules as JSON, not as pipe-joined text.

    Two traps live in the text form and both cost a cycle elsewhere in this platform: a boolean cast to text arrives as
    "true"/"false" (never "t"), so comparing to "t" silently reads every rule as inactive, and any rationale containing
    a pipe would shift every later field. JSON has neither problem.
    """
    raw = psql(f"""
        SELECT coalesce(json_agg(row_to_json(r)), '[]'::json) FROM (
            SELECT table_name, time_column, retention_days, data_class,
                   coalesce(authorised_by, '') AS authorised_by, is_active
              FROM retention_rules
             WHERE tenant_id = {q(TENANT)}
             ORDER BY table_name, time_column
        ) r;""")
    return json.loads(raw or "[]")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not TENANT:
        print("GDS_TENANT_ID is not set", file=sys.stderr)
        return 2

    rules = load_rules()
    if not rules:
        print("no retention rule is declared, so nothing can be enforced", file=sys.stderr)
        return 1

    columns = existing_columns()
    per_rule: list[dict] = []
    errors: list[dict] = []
    deleted_total = 0
    overdue_total = 0
    evaluated = 0
    skipped = 0

    for rule in rules:
        table, column, days = rule["table_name"], rule["time_column"], rule["retention_days"]
        entry = {"table": table, "column": column, "retention_days": days, "data_class": rule["data_class"]}
        if not rule["is_active"] or not rule["authorised_by"]:
            skipped += 1
            entry["outcome"] = "skipped: rule has no authorising basis" if not rule["authorised_by"] else "skipped: inactive"
            per_rule.append(entry)
            continue
        if not IDENT.match(table) or not IDENT.match(column):
            errors.append({"table": table, "error": "identifier is not a plain SQL name"})
            entry["outcome"] = "error: unsafe identifier"
            per_rule.append(entry)
            continue
        if table not in columns or column not in columns[table]:
            errors.append({"table": table, "column": column, "error": "table or column does not exist"})
            entry["outcome"] = "error: table or column missing"
            per_rule.append(entry)
            continue

        evaluated += 1
        window = f"now() - interval '{days} days'"
        try:
            overdue = int(psql(f'SELECT count(*) FROM "{table}" WHERE "{column}" < {window};') or 0)
            overdue_total += overdue
            entry["overdue"] = overdue
            if args.dry_run:
                entry["deleted"] = 0
                entry["outcome"] = "dry run"
            else:
                # DELETE ... RETURNING counted in the same statement, so the number recorded is the number removed.
                removed = int(psql(f'WITH del AS (DELETE FROM "{table}" WHERE "{column}" < {window} RETURNING 1) '
                                   f'SELECT count(*) FROM del;') or 0)
                deleted_total += removed
                entry["deleted"] = removed
                entry["outcome"] = "enforced"
                entry["remaining_overdue"] = int(psql(
                    f'SELECT count(*) FROM "{table}" WHERE "{column}" < {window};') or 0)
        except RuntimeError as exc:
            errors.append({"table": table, "error": str(exc)})
            entry["outcome"] = "error"
        per_rule.append(entry)
        print(f"  {table}.{column}: {days}d window, overdue {entry.get('overdue', 0)}, "
              f"deleted {entry.get('deleted', 0)} ({entry['outcome']})")

    status = "error" if errors and not evaluated else ("partial" if errors else "ok")
    psql(f"""
        INSERT INTO retention_runs (tenant_id, rules_evaluated, rules_skipped, rows_deleted, overdue_before,
                                    per_rule, errors, dry_run, status)
        VALUES ({q(TENANT)}, {evaluated}, {skipped}, {deleted_total}, {overdue_total},
                {q(json.dumps(per_rule))}::jsonb, {q(json.dumps(errors))}::jsonb,
                {'true' if args.dry_run else 'false'}, {q(status)});""")

    print(f"retention run: {evaluated} rule(s) enforced, {skipped} skipped, {overdue_total} row(s) were overdue, "
          f"{deleted_total} deleted, {len(errors)} error(s), status {status}"
          f"{' (dry run)' if args.dry_run else ''}")
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
