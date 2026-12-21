"""Every route must declare how it is authenticated (P4 / B21).

Before this, the schema had no securitySchemes and 0 of 324 operations said how they were
protected, so a generated client could not distinguish /auth/login from /findings. These tests
pin the declarations to the routes that actually exist, so a new route cannot ship undeclared.

DECLARING SOMETHING IS NOT THE SAME AS DECLARING THE TRUTH. The first version of the declaration
classified by path prefix and got 25 of 457 operations wrong: all 22 /kernel/* routes were published
as needing the user session when they verify a BRIDGE_API_KEY bearer, /auth/refresh was published as
public when it needs the refresh cookie, /bridge/health was published as machine-authenticated when it
is the probe a caller uses before it holds a key, and /billing/plans was published as protected when
it is a public price list. Every one of those tests above still passed, because they only asked
whether SOMETHING was declared. The agreement test below asks whether the declaration matches the
app's own dependency tree, which is the question that matters.
"""
from __future__ import annotations

import pytest

from gds_api.main import _PUBLIC_OPENAPI_PATHS, app

METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
# Served by FastAPI itself rather than declared as APIRoute objects.
FRAMEWORK_PATHS = {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}


@pytest.fixture(scope="module")
def schema() -> dict:
    return app.openapi()


def test_both_schemes_are_declared(schema):
    schemes = schema["components"]["securitySchemes"]
    assert schemes["AccessCookie"]["in"] == "cookie"
    assert schemes["AccessCookie"]["name"] == "gds_access_token"
    assert schemes["BridgePlatformKey"]["scheme"] == "bearer"


def test_every_operation_declares_security(schema):
    undeclared = [
        f"{method.upper()} {path}"
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if method in METHODS and isinstance(operation, dict) and "security" not in operation
    ]
    assert undeclared == [], f"routes without a security declaration: {undeclared}"


def test_public_routes_declare_no_requirement(schema):
    for path in ("/auth/login", "/auth/register", "/health"):
        for method, operation in schema["paths"].get(path, {}).items():
            if method in METHODS:
                assert operation["security"] == [], f"{path} should require nothing"


def test_bridge_routes_use_the_platform_key(schema):
    """/bridge/health is the exception and must stay one: it is how a caller checks the bridge is up
    BEFORE it holds a key, and it returns registry state rather than tenant data."""
    bridge = [p for p in schema["paths"] if p.startswith("/bridge") and p != "/bridge/health"]
    assert bridge, "expected bridge routes to exist"
    for path in bridge:
        for method, operation in schema["paths"][path].items():
            if method in METHODS:
                assert {"BridgePlatformKey": []} in operation["security"], path

    health = schema["paths"]["/bridge/health"]
    assert health["get"]["security"] == [], "/bridge/health must stay reachable without a key"


def test_kernel_routes_use_the_platform_key_not_the_user_session(schema):
    """22 operations were published as cookie-authenticated. A client built from that schema sends a
    session cookie to the agent kernel's own API and is refused, with nothing in the docs to explain
    why. Measured 21 Dec 2026: every /kernel/* route refuses an anonymous caller and none of them
    reads get_current_user."""
    from test_auth_contract import MACHINE_AUTH

    expected = {e.split(" ", 1)[1] for e in MACHINE_AUTH if e.split(" ", 1)[1].startswith("/kernel")}
    kernel = {p for p in schema["paths"] if p.startswith("/kernel")}
    assert kernel == expected, f"kernel paths drifted from the contract: {kernel ^ expected}"
    for path in sorted(kernel):
        for method, operation in schema["paths"][path].items():
            if method in METHODS:
                assert {"BridgePlatformKey": []} in operation["security"], path
                assert {"AccessCookie": []} not in operation["security"], f"{path} cannot take a session"


def test_each_machine_mechanism_is_named_for_what_it_verifies(schema):
    """A bearer is not a bearer: the bridge key, the repository token and the Stripe signature are
    three different credentials, and a client told "bearer" for all three cannot tell which to send."""
    schemes = schema["components"]["securitySchemes"]
    assert schemes["RefreshCookie"]["name"] == "gds_refresh_token"
    assert schemes["StripeSignature"]["name"] == "Stripe-Signature"
    assert schemes["RepositoryToken"]["scheme"] == "bearer"
    assert schemes["HeartbeatSignature"]["scheme"] == "hmac-sha256"
    assert "signature" in schemes["HeartbeatSignature"]["description"]

    expected = {
        "/auth/refresh": "RefreshCookie",
        "/agents/heartbeat": "HeartbeatSignature",
        "/billing/webhook": "StripeSignature",
        "/ci/gate": "RepositoryToken",
    }
    for path, scheme in expected.items():
        operations = [m for m in schema["paths"].get(path, {}) if m in METHODS]
        assert operations, f"{path} is missing from the schema"
        for method in operations:
            assert {scheme: []} in schema["paths"][path][method]["security"], path


def test_the_declaration_agrees_with_the_apps_own_dependency_tree(schema):
    """The guard that would have caught the 25 wrong declarations on the first run.

    PUBLIC_BY_DESIGN and MACHINE_AUTH are the same lists the auth contract measures behaviour
    against, so the published docs and the live refusals cannot drift apart: an operation declared
    public must be one the contract expects to answer anonymously, and an operation declared with a
    machine mechanism must be one the contract expects to refuse an anonymous caller without a
    session.
    """
    from test_auth_contract import MACHINE_AUTH, PUBLIC_BY_DESIGN, _endpoint_inventory

    machine_schemes = {
        "BridgePlatformKey", "RefreshCookie", "HeartbeatSignature", "StripeSignature", "RepositoryToken"
    }
    wrong = []
    for endpoint, protected in sorted(_endpoint_inventory().items()):
        method, path = endpoint.split(" ", 1)
        operation = (schema["paths"].get(path) or {}).get(method.lower())
        if operation is None:
            wrong.append((endpoint, "missing from the schema"))
            continue
        declared = {name for requirement in operation.get("security", []) for name in requirement}
        if endpoint in PUBLIC_BY_DESIGN:
            if declared:
                wrong.append((endpoint, f"declared {sorted(declared)}, measured public"))
        elif endpoint in MACHINE_AUTH:
            if not declared & machine_schemes:
                wrong.append((endpoint, f"declared {sorted(declared)}, measured machine"))
        elif protected:
            if declared != {"AccessCookie"}:
                wrong.append((endpoint, f"declared {sorted(declared)}, measured cookie"))
        elif not declared:
            wrong.append((endpoint, "declared public but the app does not mark it public or machine"))
    assert wrong == [], f"declarations that disagree with the dependency tree: {wrong}"


def test_a_machine_declaration_is_behaviourally_true(schema):
    """One measured refusal per machine mechanism, so the docs cannot describe a guard that is not
    there. No database and no socket: each route refuses before it touches either."""
    from fastapi.testclient import TestClient

    from gds_api.main import app as fastapi_app

    client = TestClient(fastapi_app)
    for method, path in (
        ("GET", "/kernel/status"),
        ("GET", "/bridge/missions"),
        ("POST", "/ci/gate"),
        ("POST", "/billing/webhook"),
        ("POST", "/auth/refresh"),
    ):
        response = client.request(method, path, json={})
        assert response.status_code != 200, f"{path} answered 200 without its credential"
        assert response.status_code in (400, 401, 422, 503), (
            f"{path} answered {response.status_code} anonymously; expected a refusal, not a success")


def test_protected_routes_use_the_access_cookie(schema):
    checked = 0
    for path in ("/findings", "/missions", "/cloud/posture/score"):
        for method, operation in (schema["paths"].get(path) or {}).items():
            if method in METHODS:
                assert {"AccessCookie": []} in operation["security"], path
                checked += 1
    assert checked, "none of the expected protected routes were present"


def test_public_allowlist_matches_real_routes(schema):
    """A stale allowlist entry would silently mark a real route public."""
    # Compare against the published schema, which is what clients actually read, rather than
    # app.routes - a router included with its own prefix does not necessarily appear there in
    # the same shape the schema publishes.
    published = set(schema["paths"])
    unknown = {p for p in _PUBLIC_OPENAPI_PATHS if p not in published and p not in FRAMEWORK_PATHS}
    assert unknown == set(), f"allowlist names routes that do not exist: {unknown}"



def _route_pairs(routes) -> list[tuple[str, str]]:
    """Every (path, method) the route table actually holds.

    On this FastAPI version an included router stays an `_IncludedRouter` wrapper, so a filter for
    APIRoute finds only the handful of health routes and reports every real endpoint as absent - the
    same trap that once made a whole coverage test pass while measuring nothing. The wrapper keeps its
    children on `original_router`, so the walk has to descend into it.
    """
    pairs: list[tuple[str, str]] = []
    for route in routes:
        children = getattr(getattr(route, "original_router", None), "routes", None)
        if children is not None:
            pairs.extend(_route_pairs(children))
            continue
        path = getattr(route, "path", None)
        for method in (getattr(route, "methods", None) or []):
            if path:
                pairs.append((path, method.upper()))
    return pairs


def test_no_path_is_served_by_two_routers():
    """Two routers claiming one path and method publish one operation and lose the other.

    Measured 21 Dec 2026: gds_api/gap_routes.py registered GET /approvals and
    POST /approvals/{id}/decide after gds_api/approvals.py already served both. Starlette routes to
    the FIRST match, so the legacy copy never handled a request - but openapi() writes
    paths[path][method] as it walks the table, so the later registration overwrote the canonical
    operation in the published document. The spec then described a decide call taking `decision` as a
    required query parameter, needing no request body and implying no permission, while the live
    route requires a JSON body and approvals:decide.

    THIS IS ASSERTED ON THE ROUTE TABLE, NOT ON THE SPEC. A first version of this test counted
    operationIds in app.openapi() and passed while the duplicate was still present, because openapi()
    had already collapsed the two into one key - a guard that measured the symptom after the evidence
    was gone. The table is where both registrations still exist.
    """
    from collections import Counter

    counts = Counter(_route_pairs(app.routes))
    duplicates = {pair: count for pair, count in counts.items() if count > 1}
    assert duplicates == {}, (
        "these paths are served by more than one router, so the published document describes only "
        f"one of them: {duplicates}"
    )


def test_the_duplicate_check_would_actually_catch_a_duplicate():
    """The walker above is only worth having if it finds a duplicate. Two routers on one path is the
    exact shape that shipped, built here in miniature."""
    from fastapi import APIRouter, FastAPI

    first, second = APIRouter(prefix="/approvals"), APIRouter(prefix="/approvals")

    @first.get("")
    async def list_approvals():  # noqa: D401 - shape only
        return []

    @second.get("")
    async def list_approvals_again():
        return []

    probe = FastAPI()
    probe.include_router(first)
    probe.include_router(second)
    pairs = _route_pairs(probe.routes)
    assert pairs.count(("/approvals", "GET")) == 2, pairs


def test_the_approval_decision_is_published_as_a_body_not_a_query_string(schema):
    """The concrete case behind the duplicate, asserted on the shape rather than the name: a decision
    is a document with a justification, not a query parameter."""
    operation = schema["paths"]["/approvals/{approval_id}/decide"]["post"]
    assert "requestBody" in operation, "a decision without a body cannot carry its justification"
    query_params = [p["name"] for p in operation.get("parameters", []) if p.get("in") == "query"]
    assert query_params == [], f"decision must not be a query parameter: {query_params}"
