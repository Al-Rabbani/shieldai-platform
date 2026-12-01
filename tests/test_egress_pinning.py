"""Guards for address pinning in the egress proxy.

SOCKS4 carries an address, not a name, so a hostname allowlist refused every port of an nmap scan
that had resolved the right host. The pin is the fix, and these tests hold the line that it widens
reachability to an allowlisted name's own addresses and to nothing else.
"""
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/pentest_runner"))

import egress_proxy as ep  # noqa: E402

PUBLIC = "93.184.216.34"


@pytest.fixture(autouse=True)
def clean_pins():
    with ep._pin_lock:
        ep._pinned.clear()
    yield
    with ep._pin_lock:
        ep._pinned.clear()


def fake_resolver(mapping):
    def getaddrinfo(host, port, *args, **kwargs):
        if host not in mapping:
            raise socket.gaierror(-2, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))
                for ip in mapping[host]]
    return getaddrinfo


def test_a_name_on_the_allowlist_pins_its_own_addresses(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolver({"allowed.test": [PUBLIC]}))
    assert ep.pin_host("allowed.test") == {PUBLIC}
    assert ep.hosts_for_address(PUBLIC) == {"allowed.test"}


def test_a_blocked_address_is_never_pinned(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo",
                        fake_resolver({"sneaky.test": ["127.0.0.1", "169.254.169.254"]}))
    assert ep.pin_host("sneaky.test") == set()
    assert ep.hosts_for_address("127.0.0.1") == set()


def test_a_name_that_does_not_resolve_pins_nothing(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolver({}))
    assert ep.pin_host("gone.test") == set()


def test_the_permit_check_accepts_an_allowlisted_address_on_an_allowed_port(monkeypatch):
    """This is the nmap case: an address arrives where a name was expected."""
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolver({"allowed.test": [PUBLIC]}))
    ep.pin_host("allowed.test")
    handler = ep.Handler.__new__(ep.Handler)
    handler.server = type("S", (), {"allowed": {("allowed.test", None)}})()
    assert handler._permitted(PUBLIC, 443) is True
    assert handler._permitted(PUBLIC, 22) is True


def test_an_address_no_allowlisted_host_resolves_to_is_refused(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolver({"allowed.test": [PUBLIC]}))
    ep.pin_host("allowed.test")
    handler = ep.Handler.__new__(ep.Handler)
    handler.server = type("S", (), {"allowed": {("allowed.test", None)}})()
    assert handler._permitted("198.51.100.7", 443) is False


def test_a_port_that_is_not_allowed_stays_refused_even_by_address(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolver({"allowed.test": [PUBLIC]}))
    ep.pin_host("allowed.test")
    handler = ep.Handler.__new__(ep.Handler)
    handler.server = type("S", (), {"allowed": {("allowed.test", 443)}})()
    assert handler._permitted(PUBLIC, 443) is True
    assert handler._permitted(PUBLIC, 80) is False


def test_an_empty_dns_answer_is_logged_as_an_answer_not_a_denial():
    source = (ROOT / "apps/pentest_runner/egress_proxy.py").read_text()
    assert '"decision": "allow" if answers else "deny"' not in source
    assert "no record of this type" in source


def test_both_copies_of_the_proxy_are_the_same_file():
    """The runner's copy is what runs; the image's copy is baked. Divergence is silent."""
    a = (ROOT / "apps/pentest_runner/egress_proxy.py").read_text()
    b = (ROOT / "deploy/docker/egress-proxy/egress_proxy.py").read_text()
    assert a == b, "the runner copy and the image copy of the egress proxy have diverged"
