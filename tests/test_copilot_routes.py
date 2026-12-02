"""The Co-Pilot API must exist, be reachable, and be gated.

The five test files that came with the port were not kept. Every one asserts on frontend source text
("const [missionMode, setMissionMode] = useState(false);") or on the exact spelling of a line in main.py
("app.include_router(copilot_orchestrate_api.router)"), and one reads Path("/opt/gds-os"), which cannot exist on a
CI runner. They would have shipped red on main while proving nothing about the endpoints, and a permanently red
suite is how a real regression gets ignored.

These assertions use what a caller can observe. app.openapi() is the right source rather than app.routes: on this
FastAPI version an included router stays an _IncludedRouter object instead of being flattened into APIRoute, so
filtering app.routes for APIRoute finds 5 health routes and reports every real endpoint as missing.
"""

from __future__ import annotations

import pytest

from gds_api.main import app

COPILOT_OPERATIONS = {
    ("/copilot/capabilities", "get"),
    ("/copilot/memory", "get"),
    ("/copilot/memory", "post"),
    ("/copilot/memory/{memory_id}", "delete"),
    ("/copilot/mission/orchestrate", "post"),
    ("/copilot/voice/speak", "post"),
    ("/copilot/voice/transcribe", "post"),
}


def _spec() -> dict:
    return app.openapi()


def test_every_copilot_operation_is_published():
    paths = _spec()["paths"]
    missing = sorted(f"{m.upper()} {p}" for p, m in COPILOT_OPERATIONS if m not in paths.get(p, {}))
    assert not missing, f"copilot operations not published: {missing}"


@pytest.mark.parametrize("path,method", sorted(COPILOT_OPERATIONS))
def test_each_copilot_operation_declares_its_authentication(path, method):
    """An operation with no security requirement is advertised as open, and callers treat it that way."""
    op = _spec()["paths"][path][method]
    security = op.get("security")
    assert security, f"{method.upper()} {path} declares no security requirement, so nothing authenticates it"


def test_the_mission_path_is_rate_limited():
    """Orchestration calls a model and costs money; an unthrottled route is an unbounded bill.

    Rate limiting is a runtime dependency and is not expressible in OpenAPI, so this one reads the module. It is a
    source assertion about the API (not about frontend text), and it fails if the limiter is dropped from the route.
    """
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "apps" / "api" / "gds_api" / "copilot_orchestrate_api.py").read_text()
    # The exact declaration, not a window around the path string. The path is named three times in this module (the
    # docstring, the decorator, and the router prefix), so any proximity search proves nothing about which one it hit.
    assert 'dependencies=[Depends(tenant_rate_limit("copilot_orchestrate"' in src, (
        "the orchestrate route no longer declares the tenant rate limiter in its dependency list"
    )
