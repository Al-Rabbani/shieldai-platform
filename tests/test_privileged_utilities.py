"""Guards for the host privileged-utility inventory (ISO 27001 8.18).

The defect these exist for: an overlay snapshot lives on the SAME device as /, so `-xdev` does not exclude container
storage, and one image pull added 8 "new" setuid binaries under /var/lib/containerd and failed the control while the
host was unchanged. A prune that is only asserted in a comment is how that comes back.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ops/privileged_utilities.py"


@pytest.fixture(scope="module")
def pu():
    spec = importlib.util.spec_from_file_location("privileged_utilities", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["privileged_utilities"] = module
    spec.loader.exec_module(module)
    return module


def test_every_container_root_is_pruned(pu):
    cmd = pu.find_command("-4000")
    joined = " ".join(cmd)
    assert "-xdev" in cmd
    for root in pu.CONTAINER_ROOTS:
        assert root in cmd, f"{root} is not pruned"
        idx = cmd.index(root)
        assert cmd[idx - 1] == "-path", f"{root} is not passed as a -path argument"
        assert cmd[idx + 1] == "-prune", f"{root} is not pruned"
    assert "containerd" in joined and "docker" in joined


def test_container_storage_roots_cover_the_two_runtimes(pu):
    roots = pu.CONTAINER_ROOTS
    assert any("containerd" in r for r in roots)
    assert any("/docker" in r for r in roots)


def test_paths_under_container_storage_are_recognised(pu):
    assert pu.in_container_storage("/var/lib/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots/438/fs/usr/bin/passwd")
    assert pu.in_container_storage("/var/lib/docker/overlay2/abc/diff/usr/bin/su")
    assert pu.in_container_storage("/var/lib/containerd")


def test_host_binaries_are_not_mistaken_for_container_paths(pu):
    for host_path in ("/usr/bin/passwd", "/usr/bin/sudo", "/var/lib/containerdish/usr/bin/x", "/opt/tools/bin/nuclei"):
        assert not pu.in_container_storage(host_path), host_path


def test_a_prune_that_missed_still_cannot_pollute_the_inventory(pu, monkeypatch):
    """If find returns a container path anyway (a bind mount, a renamed root), it must not reach the record."""
    fake = (
        "4755 /usr/bin/passwd\n"
        "4755 /var/lib/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots/438/fs/usr/bin/passwd\n"
        "2755 /usr/bin/wall\n"
    )

    class Done:
        stdout = fake

    monkeypatch.setattr(pu.subprocess, "run", lambda *a, **k: Done())
    found = pu.find_mode("-4000")
    paths = [p["path"] for p in found]
    assert "/usr/bin/passwd" in paths
    assert all("containerd" not in p for p in paths), paths
    assert paths == sorted(paths)


def test_the_record_states_what_was_excluded(pu):
    source = SCRIPT.read_text()
    assert '"container_roots_excluded"' in source, "the record must say which roots were excluded"
