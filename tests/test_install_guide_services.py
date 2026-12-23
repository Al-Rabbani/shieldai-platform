"""The install guide's container list is recomputed from the script that starts them.

install/INSTALL.md told the installer to expect "temporal, qdrant, minio, nats" and that "Neo4j is
systemd-managed on this host". scripts/ops/services_up.sh starts FIVE containers - nats, neo4j,
qdrant, seaweedfs, temporal - with neo4j among them and no minio anywhere, because the MinIO
community edition was withdrawn upstream in 2026 (install/SERVICES.md, correction 1).

The cost of that error is an installer who looks for a minio container that never appears, concludes
the object store failed, and never checks the neo4j container whose healthcheck the container_health
collector reads. So the list is not prose to be trusted: it is recomputed here from the `replace`
lines that precede each `docker run`, and the guide must agree.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GUIDE = REPO / "install" / "INSTALL.md"
SERVICES_UP = REPO / "scripts" / "ops" / "services_up.sh"


def containers_started() -> set[str]:
    """Every container services_up.sh creates, taken from its `replace <name>` lines.

    `replace` is the function that removes the old container before the new `docker run`, so its
    argument is the container name by construction. A name that is replaced but never run, or run
    but never replaced, would still be wrong, so both are asserted below.
    """
    source = SERVICES_UP.read_text(encoding="utf-8")
    replaced = set(re.findall(r"^replace\s+([a-z0-9][a-z0-9_-]*)", source, re.M))
    run = set(re.findall(r"docker run -d --name\s+([a-z0-9][a-z0-9_-]*)", source))
    assert replaced == run, f"replaced={sorted(replaced)} run={sorted(run)}: these must be the same set"
    return run


def test_the_guide_names_exactly_the_containers_the_script_starts():
    started = containers_started()
    guide = GUIDE.read_text(encoding="utf-8")
    match = re.search(r"defines exactly five containers: ((?:`[a-z0-9_-]+`(?:\s*,\s*)?)+)", guide)
    assert match, "the guide no longer states the container set in a form this test can read"
    named = set(re.findall(r"`([a-z0-9_-]+)`", match.group(1)))
    assert named == started, (
        f"the guide says {sorted(named)} and services_up.sh starts {sorted(started)}"
    )


def test_the_guide_does_not_call_neo4j_systemd_managed():
    """It is a container in this repository, with a healthcheck the collector depends on."""
    guide = GUIDE.read_text(encoding="utf-8")
    assert "Neo4j is systemd-managed on this host" not in guide, (
        "the guide claims neo4j is systemd-managed; services_up.sh runs it as a container"
    )
    assert "neo4j" in containers_started()


def test_the_guide_does_not_promise_a_minio_container():
    """MinIO cannot be pulled from any public registry. Promising it makes the object store look broken."""
    guide = GUIDE.read_text(encoding="utf-8")
    named = re.search(r"defines exactly five containers: ((?:`[a-z0-9_-]+`(?:\s*,\s*)?)+)", guide)
    assert named and "minio" not in named.group(1), "the guide lists minio as a container to expect"
    assert "minio" not in containers_started()


def test_services_md_still_records_why_minio_is_gone():
    """The replacement is only defensible while the reason is written down next to it."""
    services = (REPO / "install" / "SERVICES.md").read_text(encoding="utf-8")
    assert "MinIO cannot be restored" in services
    assert "SeaweedFS" in services
