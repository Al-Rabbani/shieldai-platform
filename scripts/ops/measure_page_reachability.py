#!/usr/bin/env python3
"""Which frontend modules are actually reachable from the entry point.

The product surface has 784 page files under apps/web/src/pages and the router declares 102 routes.
A page that nothing imports is not a page: it is a file that still counts in every "how big is this
product" figure and still reads entities through the adapter, including the ones with no store. This
walks the import graph from src/main.jsx and reports what is reachable and what is not, and which
unmapped entities the unreachable files still reference.

Resolution covers what this codebase actually uses: the '@/' alias to src/, relative paths, dynamic
import(), and the extension-less specifiers Vite resolves (.jsx/.js/.ts/.tsx, /index.*).

Usage:
    python3 scripts/ops/measure_page_reachability.py
    python3 scripts/ops/measure_page_reachability.py --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WEB = REPO / "apps" / "web"
SRC = WEB / "src"
ENTRY = SRC / "main.jsx"
ADAPTER = SRC / "api" / "base44Client.js"

SOURCE_SUFFIXES = (".js", ".jsx", ".ts", ".tsx")
EXTENSIONS = ("", ".jsx", ".js", ".ts", ".tsx", ".mjs")

SPECIFIER = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(\s*|\brequire\s*\(\s*)['"]([^'"]+)['"]""",
    re.M,
)


def resolve(specifier: str, importer: Path) -> Path | None:
    if specifier.startswith("@/"):
        base = SRC / specifier[2:]
    elif specifier.startswith("."):
        base = (importer.parent / specifier).resolve()
    else:
        return None  # a package, not a file in this tree
    for extension in EXTENSIONS:
        candidate = Path(str(base) + extension)
        if candidate.is_file():
            return candidate
    for index in ("index.jsx", "index.js", "index.ts", "index.tsx"):
        candidate = base / index
        if candidate.is_file():
            return candidate
    return None


def graph() -> dict[Path, set[Path]]:
    edges: dict[Path, set[Path]] = {}
    for path in SRC.rglob("*"):
        if not path.is_file() or path.suffix not in SOURCE_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        targets = set()
        for specifier in SPECIFIER.findall(text):
            resolved = resolve(specifier, path)
            if resolved is not None:
                targets.add(resolved)
        edges[path.resolve()] = targets
    return edges


def reachable(edges: dict[Path, set[Path]]) -> set[Path]:
    seen: set[Path] = set()
    queue = deque([ENTRY.resolve()])
    while queue:
        node = queue.popleft()
        if node in seen or node not in edges:
            continue
        seen.add(node)
        queue.extend(edges[node])
    return seen


def entity_references(text: str) -> set[str]:
    return set(re.findall(r"base44\.entities\.([A-Za-z_][A-Za-z0-9_]*)\s*\.", text))


def adapter_map() -> set[str]:
    source = ADAPTER.read_text(encoding="utf-8")
    start = source.index("const ENTITY_ROUTES = {")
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
        raise SystemExit("unbalanced braces in ENTITY_ROUTES")
    return set(re.findall(r"^\s{2}([A-Za-z_][A-Za-z0-9_]*)\s*:", source[start:end], re.M))


def measure() -> dict:
    edges = graph()
    live = reachable(edges)
    mapped = adapter_map()
    modules = sorted(edges)
    dead = [p for p in modules if p not in live]

    dead_pages = [p for p in dead if (SRC / "pages") in p.parents]
    live_pages = [p for p in modules if p in live and (SRC / "pages") in p.parents]

    dead_entities: dict[str, list[str]] = {}
    for path in dead:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for name in entity_references(text) - mapped:
            dead_entities.setdefault(name, []).append(str(path.relative_to(REPO)))

    return {
        "entry": str(ENTRY.relative_to(REPO)),
        "modules": len(modules),
        "reachable": len(live),
        "unreachable": len(dead),
        "pages_total": len([p for p in modules if (SRC / "pages") in p.parents]),
        "pages_reachable": len(live_pages),
        "pages_unreachable": len(dead_pages),
        "unmapped_entities_referenced_only_by_unreachable_files": sorted(dead_entities),
        "unreachable_page_files": [str(p.relative_to(REPO)) for p in sorted(dead_pages)],
        "unmapped_entities_referenced_only_by_unreachable_files_detail": {
            name: paths for name, paths in sorted(dead_entities.items())
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = measure()
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    print(f"entry                       : {result['entry']}")
    print(f"modules under src/          : {result['modules']}")
    print(f"  reachable from the entry  : {result['reachable']}")
    print(f"  unreachable               : {result['unreachable']}")
    print(f"pages under src/pages       : {result['pages_total']}")
    print(f"  reachable                 : {result['pages_reachable']}")
    print(f"  unreachable               : {result['pages_unreachable']}")
    print(
        "unmapped entities referenced ONLY by unreachable files : "
        f"{len(result['unmapped_entities_referenced_only_by_unreachable_files'])}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
