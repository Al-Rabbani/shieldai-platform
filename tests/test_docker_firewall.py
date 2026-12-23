"""The Docker port firewall shipped for months without ever being run, and omitted the API port.

scripts/ops/gds-docker-fw.sh inserts a DROP for Docker-published ports into the DOCKER-USER chain. Nothing
referenced it: not deploy.sh, not the authoritative crontab, not any install step. A file that exists proves
nothing if nothing invokes it, so on a rebuilt host the chain stayed empty and the only thing keeping the
stateful services private was the 127.0.0.1 bind in services_up.sh.

It also did not name port 8000, the API. The API listens on 127.0.0.1:8000 behind nginx, so nothing should
publish it, and the host carried a stale `ufw allow 8000` from an earlier build - which is exactly why a port
that must never be public deserves the DROP rule.

These guards recompute the covered ports from the two files that define them instead of trusting the list.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FW = REPO / "scripts" / "ops" / "gds-docker-fw.sh"
UNIT = REPO / "deploy" / "systemd" / "gds-docker-fw.service"
DEPLOY = REPO / "scripts" / "ops" / "deploy.sh"
SERVICES_UP = REPO / "scripts" / "ops" / "services_up.sh"


def fw_ports() -> set[int]:
    match = re.search(r'^PORTS="([0-9,]+)"', FW.read_text(encoding="utf-8"), re.M)
    assert match, "gds-docker-fw.sh no longer declares PORTS in a form this test can read"
    return {int(p) for p in match.group(1).split(",") if p}


def published_ports() -> set[int]:
    """Every port services_up.sh publishes, whether bound to loopback or not.

    The loopback bind is the first defence, so a 127.0.0.1 publish is not itself a hole. It is still the
    right input here: the DROP rule is the second defence and should cover exactly the set the platform
    publishes, so that a publish changed to 0.0.0.0 by a later edit does not silently become public.
    """
    source = SERVICES_UP.read_text(encoding="utf-8")
    return {int(p) for p in re.findall(r"-p\s+(?:127\.0\.0\.1:)?(\d+):\d+", source)}


def test_every_published_container_port_is_dropped():
    missing = published_ports() - fw_ports()
    assert not missing, f"services_up.sh publishes {sorted(missing)} with no DROP rule"


def test_the_api_port_is_dropped():
    """The one port that must never be public, and the one the old list omitted."""
    assert 8000 in fw_ports(), "the API port 8000 is not in the Docker DROP list"


def test_the_rule_is_verified_not_assumed():
    """The old script discarded every error and exited 0, so a missing DOCKER-USER chain looked protected."""
    source = FW.read_text(encoding="utf-8")
    assert "verify()" in source, "no verification helper: the script cannot tell whether the rule landed"
    assert re.search(r"exit \$rc", source), "the script does not exit with the verification result"


def test_the_unit_runs_the_script_after_docker():
    unit = UNIT.read_text(encoding="utf-8")
    assert "ExecStart=/usr/local/bin/gds-docker-fw.sh" in unit
    assert re.search(r"^After=.*docker\.service", unit, re.M), "the unit can run before docker creates the chain"
    assert re.search(r"^Requires=.*docker\.service", unit, re.M)
    assert re.search(r"^RemainAfterExit=yes", unit, re.M)
    assert re.search(r"^WantedBy=multi-user\.target", unit, re.M)


def test_deploy_installs_enables_and_starts_it():
    """Installed but not enabled is the same as absent, and a failed start must fail the deploy."""
    deploy = DEPLOY.read_text(encoding="utf-8")
    assert "install -m 755 -o root -g root scripts/ops/gds-docker-fw.sh /usr/local/bin/gds-docker-fw.sh" in deploy
    assert "deploy/systemd/gds-docker-fw.service /etc/systemd/system/gds-docker-fw.service" in deploy
    assert "systemctl enable --quiet gds-docker-fw.service" in deploy
    assert "systemctl restart gds-docker-fw.service" in deploy
    match = re.search(r"if ! systemctl restart gds-docker-fw\.service[^\n]*\n\s*fail \"", deploy)
    assert match, "a failed firewall start does not fail the deploy"
