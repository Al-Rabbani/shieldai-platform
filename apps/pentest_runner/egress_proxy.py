"""Deny-by-default egress proxy for pentest task containers.

A task container sits on a Docker network with no route out. This proxy is the only way it can
reach the internet, and it refuses everything that is not explicitly allowed.

Two things make it more than a hostname filter:

1. DNS PINNING. The hostname is resolved ONCE, every resolved address is checked against the
   blocked ranges, and the connection is made to that resolved address. Checking the name and then
   letting the client re-resolve is how a rebinding attack reaches 127.0.0.1 or 169.254.169.254
   after the check passed.
2. EVERY ADDRESS IS CHECKED, not just the first. A name resolving to one public and one private
   address is refused, because the client does not choose which one the kernel picks.

Metadata, loopback, link-local, private, multicast, reserved and unspecified ranges are blocked in
both address families. A pentest task has no reason to reach the platform's own API or the cloud
metadata service, and an SSRF that lands there is the finding that becomes an incident.

Run: GDS_EGRESS_ALLOW="example.com:443,example.com:80" python3 egress_proxy.py
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import socketserver
import struct
import sys
import threading
import time
from urllib.parse import urlsplit

LISTEN_PORT = int(os.environ.get("GDS_EGRESS_PORT", "8100"))
MAX_HEADER_BYTES = 16 * 1024
# A filtered port costs the whole connect timeout, so this bounds a port scan: 36 ports at 10s
# is 360s and the task is killed at 300s, which reads as a tool failure rather than a slow target.
CONNECT_TIMEOUT = float(os.environ.get("GDS_EGRESS_CONNECT_TIMEOUT", "3.0"))

# Ranges a task may never reach, whatever the allowlist says. The allowlist is a permission to
# reach the internet, never a permission to reach the platform or the cloud control plane.
BLOCKED_V4 = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
        "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15",
        "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4", "255.255.255.255/32",
    )
]
BLOCKED_V6 = [
    ipaddress.ip_network(n)
    for n in (
        "::/128", "::1/128", "::ffff:0:0/96", "64:ff9b::/96", "100::/64", "2001:db8::/32",
        "fc00::/7", "fe80::/10", "ff00::/8",
    )
]


def load_allowlist() -> set[tuple[str, int | None]]:
    """Parse GDS_EGRESS_ALLOW into (host, port) pairs.

    A bare host means 443 and 80. A bare '*' or a CIDR is refused rather than interpreted: an
    allowlist that says '*' is not an allowlist, and a CIDR invites reaching a whole provider.

    `host:*` IS allowed, and only for a port scan: nmap must reach every port on ONE authorised host,
    and naming 65535 ports individually would be theatre. The host remains the control - the wildcard
    widens the ports on that host and never the set of hosts. Blocked ranges still apply to every
    connection, so `host:*` cannot reach loopback or link-local.
    """
    raw = os.environ.get("GDS_EGRESS_ALLOW", "").strip()
    allowed: set[tuple[str, int | None]] = set()
    for item in (part.strip() for part in raw.split(",")):
        if not item:
            continue
        if item in {"*", "0.0.0.0/0", "::/0"} or "/" in item:
            raise SystemExit(f"refusing to start: {item!r} is not a host allowlist entry")
        if item.count(":") == 1 and not item.startswith("["):
            host, _, port = item.partition(":")
            if port.strip() == "*":
                allowed.add((host.lower(), None))
                continue
            if not port.isdigit():
                raise SystemExit(f"refusing to start: bad port in {item!r}")
            allowed.add((host.lower(), int(port)))
        else:
            allowed.add((item.lower(), 443))
            allowed.add((item.lower(), 80))
    return allowed


def blocked_reason(ip: str) -> str | None:
    addr = ipaddress.ip_address(ip)
    ranges = BLOCKED_V4 if addr.version == 4 else BLOCKED_V6
    for net in ranges:
        if addr in net:
            return f"{ip} is inside {net}, which a task may never reach"
    return None


def resolve_pinned(host: str, port: int) -> tuple[str, str | None]:
    """Resolve once and return (address, refusal_reason).

    Every address is checked. If any is blocked the whole name is refused: the client cannot
    control which address the kernel would have used, so one blocked address is enough to refuse.
    """
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        return "", f"could not resolve {host}: {exc}"
    if not infos:
        return "", f"{host} resolved to no address"
    seen: list[str] = []
    for info in infos:
        ip = info[4][0]
        if ip in seen:
            continue
        seen.append(ip)
        reason = blocked_reason(ip)
        if reason:
            return "", reason
    return seen[0], None


def permits(allowed, host: str, port: int) -> bool:
    """True when this host:port is on the task's allowlist.

    A (host, None) entry means "this host on every port", which is what a port scan legitimately
    needs; everything else must match host AND port. A request that names an ADDRESS instead of a
    name (SOCKS4 always does) is permitted only when an allowlisted host resolved to that address.
    """
    def entry_permits(entry_host: str) -> bool:
        return any(h == entry_host and (p is None or p == port) for h, p in allowed)

    if entry_permits(host):
        return True
    if not hosts_for_address(host):
        # The name may simply not have been asked for yet; pin once, then decide.
        for entry_host, _port in allowed:
            pin_host(entry_host)
    return any(entry_permits(entry_host) for entry_host in hosts_for_address(host))


def decide(allowed, host: str, port: int) -> tuple[str, str | None]:
    """One decision, whichever transport asked: HTTP CONNECT, plain HTTP, or SOCKS.

    This lives at module level because the SOCKS listener had no access to the HTTP handler's copy.
    It called a method on the SERVER object that never existed, so every SOCKS connection raised
    AttributeError and was closed without a reply: curl reported "connection to proxy closed" and
    nmap reported every port closed, in 0.04 seconds, with exit 0. Nothing was logged, because the
    exception happened before the decision was recorded - the same silent nothing as an unproxied
    nuclei, one layer deeper.
    """
    if not permits(allowed, host.lower(), port):
        return "", f"{host}:{port} is not in this task's egress allowlist"
    return resolve_pinned(host, port)


def _log(entry: dict) -> None:
    entry["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    sys.stdout.write(json.dumps(entry, sort_keys=True) + "\n")
    sys.stdout.flush()


def relay_pair(client: socket.socket, upstream: socket.socket) -> None:
    """Relay both directions until each side closes. Shared by the HTTP and SOCKS paths."""
    client.settimeout(120)
    upstream.settimeout(120)

    def pump(src: socket.socket, dst: socket.socket) -> None:
        try:
            while True:
                chunk = src.recv(65536)
                if not chunk:
                    break
                dst.sendall(chunk)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    threading.Thread(target=pump, args=(client, upstream), daemon=True).start()
    pump(upstream, client)


# --- pinned addresses ---------------------------------------------------------------------------
#
# nmap speaks SOCKS4, and SOCKS4 carries an ADDRESS, not a name: the tool resolves the target itself
# and then asks the proxy to connect to 203.0.113.10:443. An allowlist of HOSTNAMES therefore refused
# every port of a scan that had correctly resolved the one host it was allowed to reach - the run
# exited 0 with "0 open ports", which reads exactly like a closed host.
#
# The fix is to make the allowlist's own resolution the permitted address set. A host on the allowlist
# is PINNED to the addresses it resolves to, and an address is permitted only while it is one of them.
# Blocked ranges are still checked on the address itself, so a host that resolves into loopback still
# reaches nothing. The pin is refreshed whenever the DNS responder answers a name, so it tracks the
# allowlist rather than a snapshot taken at startup, and it is only ever widened by an allowlisted
# name resolving - never by a client asking for an address.

_pinned: dict[str, set[str]] = {}
_pin_lock = threading.Lock()


def pin_host(host: str) -> set[str]:
    """Resolve an allowlisted host and remember which addresses it stands for."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return set()
    addresses = {info[4][0] for info in infos if not blocked_reason(info[4][0])}
    if addresses:
        with _pin_lock:
            for address in addresses:
                _pinned.setdefault(address, set()).add(host)
    return addresses


def hosts_for_address(address: str) -> set[str]:
    """Which allowlisted hosts this address belongs to, if any."""
    with _pin_lock:
        return set(_pinned.get(address, set()))


class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def _read_head(self) -> bytes:
        data = b""
        while b"\r\n\r\n" not in data and len(data) < MAX_HEADER_BYTES:
            chunk = self.connection.recv(4096)
            if not chunk:
                break
            data += chunk
        return data

    def _permitted(self, host: str, port: int) -> bool:
        return permits(self.server.allowed, host.lower(), port)  # type: ignore[attr-defined]

    def _decide(self, host: str, port: int, method: str) -> tuple[str, str | None]:
        return decide(self.server.allowed, host, port)  # type: ignore[attr-defined]

    def _transport_failure(self, host: str, port: int, address: str, exc: OSError,
                           method: str, code: int = 502) -> None:
        """Record an ALLOWED connection that nobody answered.

        decision=allow because the policy permitted it; connected=false and transport=connect_failed
        because the port was closed or filtered. Calling this a denial made a port scan of a
        firewalled host look like the proxy blocking the tool from its own authorised target.
        """
        _log({"decision": "allow", "connected": False, "transport": "connect_failed",
              "host": host, "port": port, "pinned_ip": address, "method": method,
              "reason": f"connect to {address}:{port} failed: {exc}"})
        if method == "SOCKS":
            return
        body = f"gds-egress: connect to {address}:{port} failed: {exc}".encode()
        try:
            self.wfile.write(
                b"HTTP/1.1 " + str(code).encode() + b" Bad Gateway\r\n"
                b"Content-Type: text/plain\r\nContent-Length: " + str(len(body)).encode() +
                b"\r\nConnection: close\r\n\r\n" + body
            )
        except OSError:
            pass

    def _refuse(self, code: int, reason: str, host: str, port: int,
                limit: str | None = None) -> None:
        entry = {"decision": "deny", "host": host, "port": port, "reason": reason}
        if limit:
            # WHY it refused, so the reader can tell the authorised ceiling from a policy refusal.
            entry["limit"] = limit
        _log(entry)
        body = f"gds-egress: {reason}".encode()
        self.wfile.write(
            b"HTTP/1.1 " + str(code).encode() + b" Denied\r\n"
            b"Content-Type: text/plain\r\nContent-Length: " + str(len(body)).encode() +
            b"\r\nConnection: close\r\n\r\n" + body
        )

    def handle(self) -> None:
        head = self._read_head()
        if not head:
            return
        try:
            request_line = head.split(b"\r\n", 1)[0].decode("latin-1")
            method, target, _ = request_line.split(" ", 2)
        except ValueError:
            self._refuse(400, "malformed request line", "", 0)
            return

        # THE COUNTER IS THE PROXY'S OWN. Answered before the allowlist because it is not a request to
        # the target - it is the runner asking what this proxy charged. Logged without a "decision" key
        # so it can never be read as an allow or a deny.
        if target.rstrip("/") == "/__gds_stats":
            body = json.dumps({"spent": _actions_spent, "max": MAX_ACTIONS}).encode()
            self.wfile.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body
            )
            return

        if method.upper() == "CONNECT":
            host, _, port_text = target.partition(":")
            port = int(port_text or 443)
            address, reason = self._decide(host, port, "CONNECT")
            if reason:
                self._refuse(403, reason, host, port)
                return
            allowed, spent = spend_action()
            if not allowed:
                self._refuse(429, f"action budget exhausted: {spent} of {MAX_ACTIONS} authorised "
                                  f"actions already spent", host, port, limit="action_budget")
                return
            try:
                upstream = socket.create_connection((address, port), timeout=CONNECT_TIMEOUT)
            except OSError as exc:
                self._transport_failure(host, port, address, exc, "CONNECT")
                return
            _log({"decision": "allow", "host": host, "port": port, "pinned_ip": address,
                  "method": "CONNECT"})
            self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            self.wfile.flush()
            self._relay(upstream)
            return

        # Plain HTTP: the request line carries an absolute URI.
        parts = urlsplit(target)
        if not parts.hostname:
            self._refuse(400, "absolute URI required for plain HTTP", target, 0)
            return
        # The default port follows the SCHEME. Defaulting an https:// URI to 80 denied a host that
        # was on the allowlist for 443, and would have sent a TLS request to a cleartext port if 80
        # had been allowed - the log said "not in this task's egress allowlist" for port 80 and the
        # allowlist looked correct.
        if parts.scheme.lower() == "https":
            self._refuse(
                400,
                "an https URL was sent without CONNECT, so it cannot be tunnelled; "
                "use CONNECT for TLS or an http:// URL for cleartext",
                parts.hostname, parts.port or 443)
            return
        port = parts.port or 80
        address, reason = self._decide(parts.hostname, port, method)
        if reason:
            self._refuse(403, reason, parts.hostname, port)
            return
        allowed, spent = spend_action()
        if not allowed:
            self._refuse(429, f"action budget exhausted: {spent} of {MAX_ACTIONS} authorised "
                              f"actions already spent", parts.hostname, port,
                         limit="action_budget")
            return
        try:
            upstream = socket.create_connection((address, port), timeout=CONNECT_TIMEOUT)
        except OSError as exc:
            self._transport_failure(parts.hostname, port, address, exc, method)
            return
        _log({"decision": "allow", "host": parts.hostname, "port": port, "pinned_ip": address,
              "method": method})
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        header_bytes, _, remainder = head.partition(b"\r\n\r\n")
        lines = header_bytes.split(b"\r\n")
        kept = [ln for ln in lines[1:] if ln and not ln.lower().startswith(b"connection:")]
        kept.append(b"Connection: close")
        outgoing = (
            f"{method} {path} HTTP/1.1".encode("latin-1")
            + b"\r\n" + b"\r\n".join(kept) + b"\r\n\r\n" + remainder
        )
        upstream.sendall(outgoing)
        self._relay(upstream)

    def _relay(self, upstream: socket.socket) -> None:
        """Relay both directions until each side closes.

        Two threads, not one loop: a tunnel is bidirectional, and reading one side first blocks
        until that side has something to say - which for an HTTP request is never, because the
        request was already read by the time we get here.
        """
        self.connection.settimeout(120)
        upstream.settimeout(120)

        def pump(src: socket.socket, dst: socket.socket) -> None:
            try:
                while True:
                    chunk = src.recv(65536)
                    if not chunk:
                        break
                    dst.sendall(chunk)
            except OSError:
                pass
            finally:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        up = threading.Thread(target=pump, args=(self.connection, upstream), daemon=True)
        down = threading.Thread(target=pump, args=(upstream, self.connection), daemon=True)
        up.start()
        down.start()
        up.join(timeout=120)
        down.join(timeout=120)

# --- DNS ---------------------------------------------------------------------------------------
#
# Docker gives an internal network NO external resolver, and `dns=` cannot fix it: the embedded
# resolver forwards nothing out of an internal network. A tool that resolves locally therefore never
# starts a request - nuclei reported "no address found for host" and completed in microseconds while
# sending nothing at all, which reads like "the target is clean".
#
# So the proxy answers DNS itself, and only for names on the task's allowlist. That both makes
# resolution work and keeps the allowlist meaningful: without it, the only way to give a tool DNS
# would be to hand it a public resolver, which turns DNS queries into an egress channel the allowlist
# does not cover.

DNS_PORT = int(os.environ.get("GDS_EGRESS_DNS_PORT", "53"))
QTYPE_A, QTYPE_AAAA, QTYPE_ANY = 1, 28, 255


def parse_dns_question(data: bytes):
    """Return (name, qtype, qclass, question_bytes) for a single-question query."""
    if len(data) < 12:
        return None
    if struct.unpack("!H", data[4:6])[0] != 1:
        return None
    offset, labels = 12, []
    while offset < len(data):
        length = data[offset]
        if length == 0:
            offset += 1
            break
        if length & 0xC0:
            return None
        labels.append(data[offset + 1:offset + 1 + length].decode("latin-1"))
        offset += 1 + length
    if offset + 4 > len(data):
        return None
    qtype, qclass = struct.unpack("!HH", data[offset:offset + 4])
    return ".".join(labels), qtype, qclass, data[12:offset + 4]


def build_dns_response(query_id: int, question: bytes, answers: list, rcode: int = 0) -> bytes:
    flags = 0x8180 | (rcode & 0x0F)  # QR + RD + RA, plus the rcode
    header = struct.pack("!HHHHHH", query_id, flags, 1, len(answers), 0, 0)
    body = question
    for rtype, rdata in answers:
        body += b"\xc0\x0c" + struct.pack("!HHIH", rtype, 1, 60, len(rdata)) + rdata
    return header + body


class DNSHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        data, sock = self.request
        parsed = parse_dns_question(data)
        if not parsed:
            return
        name, qtype, _qclass, question = parsed
        query_id = struct.unpack("!H", data[:2])[0]
        allowed_hosts = {host for host, _port in self.server.allowed}  # type: ignore[attr-defined]

        if name.lower() not in allowed_hosts:
            _log({"decision": "deny", "dns": name, "reason": "not in this task's egress allowlist"})
            sock.sendto(build_dns_response(query_id, question, [], 3), self.client_address)
            return

        # Answering a name is also the moment its addresses become reachable by address, so the pin
        # follows the allowlist's own resolution rather than a snapshot taken at startup.
        pin_host(name)
        try:
            infos = socket.getaddrinfo(name, None)
        except socket.gaierror as exc:
            _log({"decision": "deny", "dns": name, "reason": f"resolution failed: {exc}"})
            sock.sendto(build_dns_response(query_id, question, [], 3), self.client_address)
            return

        answers: list[tuple[int, bytes]] = []
        for info in infos:
            ip = info[4][0]
            # A name that resolves into a blocked range answers with nothing, so resolution cannot
            # be used to discover or reach the platform's own network.
            if blocked_reason(ip):
                continue
            if info[0] == socket.AF_INET and qtype in (QTYPE_A, QTYPE_ANY):
                answers.append((QTYPE_A, socket.inet_aton(ip)))
            elif info[0] == socket.AF_INET6 and qtype in (QTYPE_AAAA, QTYPE_ANY):
                answers.append((QTYPE_AAAA, socket.inet_pton(socket.AF_INET6, ip)))

        # NOERROR with an empty answer, NOT NXDOMAIN, when the name exists but has no address of
        # the requested type. NXDOMAIN asserts the name does not exist, and answering that for the
        # AAAA query of an IPv4-only host is a false statement a resolver is entitled to act on.
        # NOERROR with zero answers is a correct ANSWER, not a denial: logging it as a deny made a
        # healthy IPv4-only name look like a blocked one in the run's decision log.
        _log({"decision": "allow", "dns": name, "qtype": qtype, "answers": len(answers),
              "note": "" if answers else "no record of this type; NOERROR with an empty answer"})
        sock.sendto(build_dns_response(query_id, question, answers, 0), self.client_address)


class SocksServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class DNSServer(socketserver.ThreadingUDPServer):
    daemon_threads = True
    allow_reuse_address = True


# --- SOCKS -------------------------------------------------------------------------------------
#
# An HTTP proxy can only carry HTTP. nmap opens a TCP connection per port and speaks SOCKS4; sqlmap
# speaks SOCKS5. Without this listener those tools have no route at all and simply never connect -
# the same silent nothing that an unproxied nuclei produced.
#
# The decision is IDENTICAL to the HTTP path: the same allowlist, the same blocked ranges, the same
# resolve-once-then-connect pinning, and the same JSON decision log.

SOCKS_PORT = int(os.environ.get("GDS_EGRESS_SOCKS_PORT", "1080"))

# THE ACTION BUDGET IS ENFORCED HERE because this is the only process that sees every connection a
# tool makes. 0 means no budget was set (a substrate task that is not a governed scan).
MAX_ACTIONS = int(os.environ.get("GDS_EGRESS_MAX_ACTIONS", "0"))
_actions_lock = threading.Lock()
_actions_spent = 0


def spend_action() -> tuple[bool, int]:
    """Claim one action from the task's budget. Returns (allowed, spent_after)."""
    global _actions_spent
    if MAX_ACTIONS <= 0:
        return True, 0
    with _actions_lock:
        if _actions_spent >= MAX_ACTIONS:
            return False, _actions_spent
        _actions_spent += 1
        return True, _actions_spent


def _socks_reply(sock, version: int, granted: bool, bind_ip: str = "0.0.0.0") -> None:
    if version == 5:
        if granted:
            sock.sendall(b"\x05\x00\x00\x01" + socket.inet_aton("0.0.0.0") + (0).to_bytes(2, "big"))
        else:
            sock.sendall(b"\x05\x05\x00\x01" + socket.inet_aton("0.0.0.0") + (0).to_bytes(2, "big"))
    else:
        code = 0x5A if granted else 0x5B
        sock.sendall(b"\x00" + bytes([code]) + (0).to_bytes(2, "big") + socket.inet_aton(bind_ip))


def _read_exact(sock, count: int) -> bytes:
    buffer = b""
    while len(buffer) < count:
        chunk = sock.recv(count - len(buffer))
        if not chunk:
            raise ConnectionError("client closed")
        buffer += chunk
    return buffer


class SocksHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sock = self.request
        try:
            version = _read_exact(sock, 1)[0]
            if version == 5:
                host, port = self._socks5(sock)
            elif version == 4:
                host, port = self._socks4(sock)
            else:
                return
        except (ConnectionError, OSError, IndexError):
            return
        if not host:
            return

        address, reason = self._decide(host, port)
        if reason:
            _log({"decision": "deny", "host": host, "port": port, "method": f"SOCKS{version}",
                  "reason": reason})
            _socks_reply(sock, version, False)
            return
        allowed, spent = spend_action()
        if not allowed:
            _log({"decision": "deny", "limit": "action_budget", "host": host, "port": port,
                  "method": f"SOCKS{version}",
                  "reason": (f"action budget exhausted: {spent} of {MAX_ACTIONS} authorised "
                             f"actions already spent")})
            _socks_reply(sock, version, False)
            return
        try:
            upstream = socket.create_connection((address, port), timeout=CONNECT_TIMEOUT)
        except OSError as exc:
            # Allowed by policy, unanswered by the target: a port scan result, not a refusal.
            _log({"decision": "allow", "connected": False, "transport": "connect_failed",
                  "host": host, "port": port, "pinned_ip": address,
                  "method": f"SOCKS{version}",
                  "reason": f"connect to {address}:{port} failed: {exc}"})
            _socks_reply(sock, version, False)
            return
        _log({"decision": "allow", "host": host, "port": port, "method": f"SOCKS{version}",
              "pinned_ip": address})
        _socks_reply(sock, version, True)
        relay_pair(sock, upstream)

    def _socks5(self, sock) -> tuple[str, int]:
        methods = _read_exact(sock, _read_exact(sock, 1)[0])
        if 0x00 not in methods:
            sock.sendall(b"\x05\xff")
            return "", 0
        sock.sendall(b"\x05\x00")
        header = _read_exact(sock, 4)
        if header[1] != 0x01:  # CONNECT only
            return "", 0
        atyp = header[3]
        if atyp == 0x01:
            host = socket.inet_ntoa(_read_exact(sock, 4))
        elif atyp == 0x03:
            host = _read_exact(sock, _read_exact(sock, 1)[0]).decode("latin-1")
        elif atyp == 0x04:
            host = socket.inet_ntop(socket.AF_INET6, _read_exact(sock, 16))
        else:
            return "", 0
        port = int.from_bytes(_read_exact(sock, 2), "big")
        return host, port

    def _socks4(self, sock) -> tuple[str, int]:
        header = _read_exact(sock, 7)
        if header[0] != 0x01:  # CONNECT only
            return "", 0
        port = int.from_bytes(header[1:3], "big")
        ip = socket.inet_ntoa(header[3:7])
        while _read_exact(sock, 1) != b"\x00":  # userid
            pass
        if ip.startswith("0.0.0."):
            # SOCKS4a: the hostname follows the userid.
            name = b""
            while True:
                byte = _read_exact(sock, 1)
                if byte == b"\x00":
                    break
                name += byte
            ip = name.decode("latin-1")
        return ip, port

    def _decide(self, host: str, port: int) -> tuple[str, str | None]:
        return decide(self.server.allowed, host, port)  # type: ignore[attr-defined]


class Proxy(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    allowed = load_allowlist()
    # Pin every allowlisted name before serving, so an address-based client is decided on from its
    # first connection rather than after a warm-up request. A name that will not resolve is simply
    # not pinned; it fails closed and the DNS responder will pin it if the task asks for it.
    for pinned_host, _pinned_port in sorted(allowed):
        pin_host(pinned_host)
    server = Proxy(("0.0.0.0", LISTEN_PORT), Handler)
    server.allowed = allowed  # type: ignore[attr-defined]
    socks = SocksServer(("0.0.0.0", SOCKS_PORT), SocksHandler)
    socks.allowed = allowed  # type: ignore[attr-defined]
    threading.Thread(target=socks.serve_forever, daemon=True).start()
    _log({"event": "socks-start", "port": SOCKS_PORT})

    try:
        dns = DNSServer(("0.0.0.0", DNS_PORT), DNSHandler)
        dns.allowed = allowed  # type: ignore[attr-defined]
        threading.Thread(target=dns.serve_forever, daemon=True).start()
        _log({"event": "dns-start", "port": DNS_PORT})
    except OSError as exc:
        # Binding 53 needs NET_BIND_SERVICE; without it the proxy still proxies, and the log says
        # DNS is unavailable rather than leaving a tool to fail with "no address found for host".
        _log({"event": "dns-unavailable", "port": DNS_PORT, "error": str(exc)})
    _log({"event": "start", "port": LISTEN_PORT, "max_actions": MAX_ACTIONS,
          "allowed": sorted(f"{h}:{p}" for h, p in allowed),
          "blocked_ranges": len(BLOCKED_V4) + len(BLOCKED_V6)})
    if not allowed:
        _log({"event": "warning",
              "detail": "allowlist is empty, so every request will be refused - deny by default"})
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
