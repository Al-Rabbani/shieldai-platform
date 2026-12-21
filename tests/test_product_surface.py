"""The product surface is the VPS, and its coverage gap is a tracked number, not a surprise (B22).

Decided by the owner on 21 December 2026: "VPS is the full product". The frontend to ship is
apps/web, the Base44 app's own 1,258 files, redirected at the VPS API through exactly one adapter.
That adapter is what makes shipping it possible and what keeps it honest: an entity the platform does
not serve returns an empty list AND records itself in unavailableEntities(), and a function the
platform does not implement throws instead of resolving with an invented object.

Measured on the day of the decision: the app asks for 464 distinct entities and 137 distinct functions;
the adapter maps 65 and 9. So 402 entity surfaces say "not available on this platform yet" and 130
function surfaces throw. That gap is the real content of "VPS is the full product" and it is now
committed as docs/product-surface/coverage-baseline.json.

These tests exist so the gap can only shrink deliberately. A page that starts reading a new entity
fails here until that entity is mapped to a real route or declared absent in the baseline, which is
the difference between a backlog and a discovery.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "apps" / "web" / "src"
ADAPTER = SRC / "api" / "base44Client.js"
BASELINE = REPO / "docs" / "product-surface" / "coverage-baseline.json"


def _block_keys(source: str, marker: str) -> set[str]:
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
    assert end is not None, f"unbalanced braces after {marker}"
    return set(re.findall(r"^\s{2}([A-Za-z_][A-Za-z0-9_]*)\s*:", source[start:end], re.M))


@pytest.fixture(scope="module")
def measured() -> dict:
    adapter = ADAPTER.read_text(encoding="utf-8")
    used_entities: set[str] = set()
    used_functions: set[str] = set()
    direct_sdk: list[str] = []
    for path in SRC.rglob("*.js*"):
        if path == ADAPTER:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "@base44/sdk" in text:
            direct_sdk.append(str(path.relative_to(REPO)))
        used_entities |= set(re.findall(r"base44\.entities\.([A-Za-z_][A-Za-z0-9_]*)\s*\.", text))
        used_functions |= set(
            re.findall(r"base44\.functions\.invoke\(\s*['\"]([A-Za-z0-9_-]+)['\"]", text)
        )
    return {
        "entities_used": used_entities,
        "entities_mapped": _block_keys(adapter, "const ENTITY_ROUTES = {"),
        "functions_used": used_functions,
        "functions_mapped": _block_keys(adapter, "const FUNCTION_ROUTES = {"),
        "direct_sdk": direct_sdk,
    }


@pytest.fixture(scope="module")
def baseline() -> dict:
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def test_the_adapter_is_the_only_route_to_the_api(measured):
    """789 of 1,258 files import { base44 } from the adapter. If even one imported the SDK directly it
    would talk to the builder app's backend and quietly show data the VPS does not have."""
    assert measured["direct_sdk"] == [], (
        f"these files bypass the adapter and reach the Base44 SDK directly: {measured['direct_sdk']}"
    )


def test_no_page_gains_an_unserved_entity_without_it_being_declared(measured, baseline):
    """The guard that turns the gap into a backlog.

    A new page reading a new entity is not a failure by itself - the page may legitimately render
    "not available". What must not happen is a page silently gaining a surface nobody decided about.
    So the computed gap must be a subset of the committed baseline: new ones fail here, and the
    baseline can only grow by someone editing it on purpose.
    """
    gap = measured["entities_used"] - measured["entities_mapped"]
    declared = set(baseline["unmapped_entities"])
    undeclared = sorted(gap - declared)
    assert undeclared == [], (
        "these entities are read by a page, are not mapped to a route, and are not declared absent: "
        f"{undeclared}. Either map them in apps/web/src/api/base44Client.js or add them to "
        "docs/product-surface/coverage-baseline.json with the reason."
    )


def test_the_baseline_does_not_carry_entities_that_are_now_served(measured, baseline):
    """The other direction: a stale baseline hides work that is already done, and a shrinking gap
    should be visible in the diff rather than buried in a file nobody re-measures."""
    declared = set(baseline["unmapped_entities"])
    stale = sorted(declared & measured["entities_mapped"])
    assert stale == [], f"these are mapped now and must leave the baseline: {stale}"
    unknown = sorted(declared - measured["entities_used"])
    assert unknown == [], f"these are in the baseline but no page reads them any more: {unknown}"


def test_function_coverage_is_pinned_the_same_way(measured, baseline):
    """A function the platform does not implement throws, which is louder than an empty list but still
    only visible when a user clicks. Pinned for the same reason as the entities."""
    gap = measured["functions_used"] - measured["functions_mapped"]
    declared = set(baseline["unmapped_functions"])
    assert sorted(gap - declared) == [], "new unmapped functions: " f"{sorted(gap - declared)}"
    assert sorted(declared & measured["functions_mapped"]) == [], "the baseline is stale"
    assert sorted(declared - measured["functions_used"]) == [], "the baseline names dead functions"


def test_the_baseline_counts_match_the_measurement(measured, baseline):
    """The numbers in the decision record are quoted in conversation and in docs; if they drift the
    quoted figure becomes a claim about a state that no longer exists."""
    assert baseline["entities_used"] == len(measured["entities_used"])
    assert baseline["entities_mapped"] == len(measured["entities_mapped"])
    assert baseline["functions_used"] == len(measured["functions_used"])
    assert baseline["functions_mapped"] == len(measured["functions_mapped"])
    assert baseline["decision"] == "VPS is the full product (owner, 21 Dec 2026)"


def test_no_document_instruction_publishes_to_var_www_by_hand():
    """web/app-v2/README.md used to say `rsync -a --delete web/app-v2/ root@<host>:/var/www/app-v2/`,
    which is the same target deploy.sh publishes the built React app to. Following it replaced a
    verified build with an unverified artifact. Publication belongs to deploy.sh and nowhere else.
    """
    offenders = []
    for path in REPO.rglob("*.md"):
        if "node_modules" in path.parts or path.name.startswith("2026-12-21-product-surface"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in re.finditer(r"^\s*(?:rsync|cp|install|scp)[^\n]*?/var/www[^\n]*$", text, re.M):
            line = match.group(0).strip()
            if line.startswith("#") or "Do not" in text[max(0, match.start() - 200):match.start()]:
                continue
            offenders.append(f"{path.relative_to(REPO)}: {line}")
    assert offenders == [], (
        "documentation must not instruct a manual publication to /var/www; "
        f"scripts/ops/deploy.sh owns that path: {offenders}"
    )
