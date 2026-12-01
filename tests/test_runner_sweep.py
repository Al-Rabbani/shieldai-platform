"""A proxy outliving its task holds a live egress policy for a finished engagement."""
from pathlib import Path

RUNNER = Path(__file__).resolve().parents[1] / "apps/pentest_runner/runner.py"


class _Container:
    def __init__(self, name: str) -> None:
        self.name = name
        self.removed = False

    def remove(self, force: bool = False) -> None:
        self.removed = True


class _Client:
    def __init__(self, containers: list[_Container]) -> None:
        self._containers = containers
        self.containers = self

    def list(self, all: bool = True, filters: dict | None = None) -> list[_Container]:
        return self._containers


def test_the_sweep_removes_a_proxy_whose_task_is_gone():
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("gds_runner_sweep", RUNNER)
    module = importlib.util.module_from_spec(spec)
    sys.modules["gds_runner_sweep"] = module
    try:
        spec.loader.exec_module(module)
    except SystemExit:  # pragma: no cover - module level guard, never reached in tests
        pass
    orphan = _Container("gds-egress-proxy-abc123")
    swept = module.sweep_orphan_proxies(_Client([orphan]))
    assert orphan.removed is True
    assert swept == ["gds-egress-proxy-abc123"]


def test_the_sweep_leaves_a_running_task_s_proxy_alone():
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("gds_runner_sweep2", RUNNER)
    module = importlib.util.module_from_spec(spec)
    sys.modules["gds_runner_sweep2"] = module
    spec.loader.exec_module(module)
    live = _Container("gds-egress-proxy-live1")
    module._active["live1"] = {"task_ref": "t", "name": live.name, "started": 0.0}
    try:
        swept = module.sweep_orphan_proxies(_Client([live]))
    finally:
        module._active.clear()
    assert live.removed is False
    assert swept == []


def test_the_runner_sweeps_at_startup():
    source = RUNNER.read_text()
    assert "sweep_orphan_proxies" in source.split("def main()", 1)[1]
