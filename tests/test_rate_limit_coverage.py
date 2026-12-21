"""B20 was recorded as done while seventeen routes that start real work had no limit at all.

Measured 21 Dec 2026: gds_api/rate_limit.py is a real Redis INCR+EXPIRE limiter and it was correctly
attached to login, register, refresh, mission create, commands, conversations, the bridge invokes, the
copilot orchestrator and the five security-scan routes. apps/api/gds_api/pentest/routes.py held
seventeen POST routes and ZERO limits, and they are the most expensive calls in the platform: an
engagement holds one of GDS_MAX_CONCURRENT (3) runner slots for minutes, a report is generated and
emailed, and the intelligence route calls an external API once per request. A loop against
/agent/engagements could hold the whole runner and starve every scheduled engagement on the host.

  POSITIVE   every POST route in the pentest and cloud-posture modules carries a tenant-keyed limit
  SAFETY     a STOP action (revoke, cancel) must NOT be throttled - a 429 on the control that stops
             work is a denial of that control
  SAFETY     the limits are keyed by TENANT, not IP: these routes are authenticated, so rotating source
             addresses must not buy capacity
  SANITY     every ceiling is within a range a human can reason about
"""

from __future__ import annotations

import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PENTEST = ROOT / "apps/api/gds_api/pentest/routes.py"
CLOUD = ROOT / "apps/api/gds_api/cloud_posture_api.py"

# Actions that STOP work. Throttling these would let a burst of attacker traffic prevent an operator
# from revoking an authorisation or cancelling a running evaluation.
STOP_ACTIONS = {
    "/authorizations/{auth_id}/revoke",
    "/posture/evaluations/{run_id}/cancel",
}

LIMIT_NAME = re.compile(r"[A-Z_]*RATE_LIMIT$")


def _routes(path: pathlib.Path) -> dict[str, dict]:
    """path -> {limited, lineno} for every POST route declared in the module."""
    tree = ast.parse(path.read_text())
    found: dict[str, dict] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call):
                continue
            func = dec.func
            if not (isinstance(func, ast.Attribute) and func.attr in {"post", "put"}):
                continue
            route = dec.args[0].value if dec.args and isinstance(dec.args[0], ast.Constant) else None
            if route is None:
                continue
            limited = False
            for kw in dec.keywords:
                if kw.arg != "dependencies":
                    continue
                for element in ast.walk(kw.value):
                    if isinstance(element, ast.Name) and LIMIT_NAME.match(element.id):
                        limited = True
            found[route] = {"limited": limited, "lineno": node.lineno, "method": func.attr}
    return found


def _limits(path: pathlib.Path) -> list[dict]:
    """Every tenant_rate_limit(...) call with its ceiling, so the numbers can be reasoned about."""
    tree = ast.parse(path.read_text())
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "tenant_rate_limit"):
            continue
        kwargs = {kw.arg: kw.value for kw in node.keywords if kw.arg}
        parent = None
        for candidate in ast.walk(tree):
            if isinstance(candidate, ast.Assign) and candidate.value is node:
                parent = candidate.targets[0].id if isinstance(candidate.targets[0], ast.Name) else None
        out.append({
            "name": parent,
            "prefix": node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else None,
            "max": getattr(kwargs.get("max_requests"), "value", None),
            "window": getattr(kwargs.get("window_seconds"), "value", None),
        })
    return out


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

def test_every_pentest_post_route_is_limited():
    routes = _routes(PENTEST)
    assert len(routes) >= 17, f"expected the seventeen pentest routes, found {len(routes)}"
    unlimited = {p: r["lineno"] for p, r in routes.items() if not r["limited"] and p not in STOP_ACTIONS}
    assert not unlimited, (
        "these routes start real work with no rate limit, so one tenant can exhaust the runner: "
        f"{unlimited}")


def test_every_cloud_posture_work_route_is_limited():
    routes = _routes(CLOUD)
    unlimited = {p: r["lineno"] for p, r in routes.items() if not r["limited"] and p not in STOP_ACTIONS}
    assert not unlimited, f"these cloud-posture routes are unlimited: {unlimited}"


def test_the_limiter_is_the_tenant_keyed_one():
    """IP keying on an authenticated route is defeated by rotating source addresses."""
    for path in (PENTEST, CLOUD):
        source = path.read_text()
        assert "from gds_api.rate_limit import tenant_rate_limit" in source, path.name
        assert "ip_rate_limit(" not in source, (
            f"{path.name} uses an IP-keyed limit on authenticated routes")


# ---------------------------------------------------------------------------
# SAFETY
# ---------------------------------------------------------------------------

def test_a_stop_action_is_never_throttled():
    for path in (PENTEST, CLOUD):
        routes = _routes(path)
        for route in STOP_ACTIONS:
            if route in routes:
                assert not routes[route]["limited"], (
                    f"{route} is a stop action and must not be throttled: a 429 there is a denial "
                    "of the control that stops work")


def test_the_stop_actions_still_exist():
    """If a stop route is renamed, the exemption above silently stops applying to anything."""
    declared = set(_routes(PENTEST)) | set(_routes(CLOUD))
    missing = STOP_ACTIONS - declared
    assert not missing, f"stop actions no longer declared: {missing}"


# ---------------------------------------------------------------------------
# SANITY
# ---------------------------------------------------------------------------

def test_every_ceiling_is_a_number_a_human_can_reason_about():
    for path in (PENTEST, CLOUD):
        for limit in _limits(path):
            assert limit["prefix"], f"an unnamed limit in {path.name}: {limit}"
            assert isinstance(limit["max"], int) and 1 <= limit["max"] <= 600, limit
            assert isinstance(limit["window"], int) and 60 <= limit["window"] <= 86400, limit


def test_the_expensive_routes_have_tight_ceilings():
    """An engagement holds one of three runner slots for minutes; six an hour is already generous."""
    limits = {limit["name"]: limit for limit in _limits(PENTEST)}
    for name in ("ENGAGEMENT_RATE_LIMIT", "PENTEST_RUN_RATE_LIMIT", "MULTI_TARGET_RATE_LIMIT"):
        assert name in limits, f"{name} is missing"
        assert limits[name]["max"] <= 6, f"{name} allows {limits[name]['max']} an hour"
        assert limits[name]["window"] == 3600
