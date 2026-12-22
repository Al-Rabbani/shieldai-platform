#!/usr/bin/env python3
"""How far the entity store route actually reaches, measured offline.

B24 is "every page wired to a real endpoint". The adapter maps 65 of the 464 entities the frontend
calls; the other 402 now fall back to GET /entities/<Name>, which serves any public table carrying a
tenant_id column. The question this answers is how many of those 402 have a table that a migration
declares - because that is the part that can be known without a host.

WHAT THIS IS NOT. It is a projection, not a measurement of the live schema. Two reasons the real
number can differ, both in the direction of the store serving more:
  - the restore has 145 public tables while migrations declare 76, so 69 tables exist that no
    migration declares. A name that matches no declared table may still have one.
  - a name that does match is a naming agreement, not proof the column set is what the route expects.
The script says which bucket each name fell in rather than collapsing the three into one number.

Usage:
    python3 scripts/ops/project_entity_coverage.py            # human summary
    python3 scripts/ops/project_entity_coverage.py --json     # the same numbers as JSON
    python3 scripts/ops/project_entity_coverage.py --write    # refresh the committed projection
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "apps" / "web" / "src"
STORE_ROUTE = Path(__file__).resolve().parents[2] / "apps" / "api" / "gds_api" / "entity_read_api.py"
ADAPTER = SRC / "api" / "base44Client.js"
MIGRATIONS = REPO / "migrations"
QUARANTINE = REPO / "apps" / "web" / "quarantine"
PROJECTION = REPO / "docs" / "product-surface" / "entity-store-projection.json"


def block_keys(source: str, marker: str) -> set[str]:
    """Keys of the object literal that starts at `marker`, read by brace depth."""
    start = source.index(marker)
    depth = 0
    end = None
    for index in range(start, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                end = index
                break
    if end is None:
        raise SystemExit(f"unbalanced braces after {marker}")
    return set(re.findall(r"^\s{2}([A-Za-z_][A-Za-z0-9_]*)\s*:", source[start:end], re.M))


def entities_used(roots: list[Path] | None = None) -> set[str]:
    """Entity names referenced under the given roots. Default: the shipped surface only."""
    names: set[str] = set()
    for root in roots or [SRC]:
        if not root.exists():
            continue
        for path in root.rglob("*.js*"):
            if path == ADAPTER:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            names |= set(re.findall(r"base44\.entities\.([A-Za-z_][A-Za-z0-9_]*)\s*\.", text))
    return names


def declared_tables() -> dict[str, bool]:
    """Every table a migration declares, and whether its own CREATE TABLE body names tenant_id.

    The tenant_id question is asked per table rather than of the whole file: a migration may add
    tenant_id to one table and create another without it, and the store route refuses a table it
    cannot scope by predicate.
    """
    tables: dict[str, bool] = {}
    pattern = re.compile(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:public\.)?([a-z_][a-z0-9_]*)",
        re.I,
    )
    for path in sorted(MIGRATIONS.rglob("*.sql")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in pattern.finditer(text):
            name = match.group(1).lower()
            body_end = text.find(");", match.end())
            body = text[match.end(): body_end if body_end != -1 else match.end() + 4000]
            has_tenant = "tenant_id" in body.lower()
            tables[name] = tables.get(name, False) or has_tenant

    # tenant_id is also added after the fact: several migrations create a table and a later one adds
    # the column. Reading only CREATE bodies classified those tables as unscopable when they are not.
    alter = re.compile(
        r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:public\.)?([a-z_][a-z0-9_]*)"
        r"[^;]*?ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?tenant_id",
        re.I | re.S,
    )
    for path in sorted(MIGRATIONS.rglob("*.sql")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in alter.finditer(text):
            name = match.group(1).lower()
            if name in tables:
                tables[name] = True
    return tables


def snake(name: str) -> str:
    """CamelCase to snake_case, keeping acronym runs and digits together.

    AIKernelSession -> ai_kernel_session, K8sPod -> k8s_pod, OTAsset -> ot_asset, LLM -> llm.
    A naive per-capital split gives a_i_kernel_session, which matches nothing.
    """
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    return spaced.lower()


def table_candidates(name: str) -> list[str]:
    """The table names an entity name could plausibly be, singular and plural.

    The platform names tables in the plural (access_reviews, api_keys, compliance_controls) while the
    frontend names entities in the singular, so an exact snake_case comparison under-reports: measured
    before this was added, 1 of 402 matched where 6 do.
    """
    base = snake(name)
    out = [base, f"{base}s", f"{base}es"]
    if base.endswith("y"):
        out.append(f"{base[:-1]}ies")
    if base.endswith("s"):
        out.append(base[:-1])
    return out


def curated_store_map() -> dict[str, str]:
    """The hand-declared store names in entity_read_api.py, parsed from that module's source.

    The store route keeps ENTITY_STORE_MAP because the plural convention cannot reach a PREFIXED table:
    ContainmentAction reads incident_containment_actions. This script did not know about it, so it
    counted ContainmentAction as having no store at all while the route had been serving it - an
    inventory that sends the next build at something that already exists. Parsed rather than imported
    because the API module needs the application's dependencies; a parse that finds nothing RAISES,
    because a silent zero here reads as "no curated mappings" and restores the over-count.
    """
    source = STORE_ROUTE.read_text(encoding="utf-8")
    start = source.find("ENTITY_STORE_MAP")
    if start < 0:
        raise SystemExit(f"{STORE_ROUTE} no longer declares ENTITY_STORE_MAP; this script's model of the "
                         "store route is stale, so it will not report a coverage figure it cannot justify")
    block = source[start:source.find("\n}", start)]
    pairs = re.findall(r'^\s{4}"(\w+)":\s*\(\s*"([a-z0-9_]+)"', block, re.M)
    if not pairs:
        raise SystemExit(f"ENTITY_STORE_MAP in {STORE_ROUTE} parsed to zero entries; the block format "
                         "changed and a silent empty map would over-count the backlog again")
    return dict(pairs)


def project(roots: list[Path] | None = None) -> dict:
    adapter = ADAPTER.read_text(encoding="utf-8")
    used = entities_used(roots)
    mapped = block_keys(adapter, "const ENTITY_ROUTES = {")
    tables = declared_tables()
    unserved = sorted(used - mapped)

    curated = curated_store_map()
    store, no_tenant, undeclared = [], [], []
    for name in unserved:
        candidates = table_candidates(name)
        # A curated mapping names a table the convention cannot derive. It is only trusted as far as the
        # migrations go: a mapped table the migrations do not declare is reported with the mapping shown,
        # never counted as served on the route's word alone.
        if name in curated:
            table = curated[name]
            if table in tables:
                (store if tables[table] else no_tenant).append(
                    {"entity": name, "table": table, "via": "entity_store_map"}
                )
                continue
            undeclared.append({"entity": name, "table_candidates": candidates, "curated_table": table})
            continue
        matched = next((c for c in candidates if c in tables), None)
        if matched is None:
            undeclared.append({"entity": name, "table_candidates": candidates})
        elif tables[matched]:
            store.append({"entity": name, "table": matched})
        else:
            no_tenant.append({"entity": name, "table": matched})

    return {
        "basis": (
            "Entities the frontend calls, the adapter's explicit map, and the tables the migrations "
            "declare. Not a measurement of the live schema: the restore holds 145 public tables and "
            "the migrations declare 76, so a name in 'undeclared_table' may still have one. The "
            "finding this number records is that the frontend's entity vocabulary and the platform's "
            "tables barely overlap, so the store route cannot close the 402."
        ),
        "entities_used": len(used),
        "entities_mapped": len(mapped),
        "entities_unserved": len(unserved),
        "store_candidates": len(store),
        "declared_without_tenant_id": len(no_tenant),
        "undeclared_table": len(undeclared),
        "tables_declared_in_migrations": len(tables),
        "store": store,
        "declared_without_tenant_id_detail": no_tenant,
        "undeclared_table_detail": undeclared,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    shipped = project([SRC])
    quarantined = project([QUARANTINE])
    combined = project([SRC, QUARANTINE])
    # The top-level figures are the COMBINED tree, because that is the finding recorded on 21 Dec
    # (402 unserved, 5 servable). The scopes below separate what ships from what was quarantined, and
    # the shipped scope is the one that matters for the product.
    result = dict(combined)
    result["scopes"] = {
        "shipped": {k: shipped[k] for k in shipped if k != "basis"},
        "quarantined": {k: quarantined[k] for k in quarantined if k != "basis"},
    }
    result["note"] = (
        "shipped = apps/web/src, the only tree the entry point reaches. quarantined = "
        "apps/web/quarantine, 908 modules nothing imported (measured 21 Dec 2026). The 402 figure in "
        "conversation and in docs/decisions/2026-12-21-entity-vocabulary.md is the combined one; the "
        "product only ever reads the shipped 44."
    )
    if args.write:
        PROJECTION.parent.mkdir(parents=True, exist_ok=True)
        PROJECTION.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {PROJECTION.relative_to(REPO)}")
        return 0
    if args.json:
        print(json.dumps(result, indent=2))
        return 0

    for label, scope in (("combined", result), ("shipped", result["scopes"]["shipped"]),
                         ("quarantined", result["scopes"]["quarantined"])):
        print(f"[{label}]")
        print(f"  entities called            : {scope['entities_used']}")
        print(f"  mapped by the adapter      : {scope['entities_mapped']}")
        print(f"  left to the store route    : {scope['entities_unserved']}")
        print(f"    table declared + tenant_id : {scope['store_candidates']}")
        print(f"    table declared, no tenant_id : {scope['declared_without_tenant_id']}")
        print(f"    table not declared in a migration : {scope['undeclared_table']}")
    print(f"tables declared in migrations : {result['tables_declared_in_migrations']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
