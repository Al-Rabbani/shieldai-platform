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
CONNECT_TIMEOUT = 10.0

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


def load_allowlist() -> set[tuple[str, int]]:
    """Parse GDS_EGRESS_ALLOW into (host, port) pairs.

    A bare host means 443 and 80. A wildcard or a CIDR is refused rather than interpreted: an
    allowlist that says '*' is not an allowlist, and a CIDR invites reaching a whole provider.
    """
    raw = os.environ.get("GDS_EGRESS_ALLOW", "").strip()
    allowed: set[tuple[str, int]] = set()
    for item in (part.strip() for part in raw.split(",")):
        if not item:
            continue
        if item in {"*", "0.0.0.0/0", "::/0"} or "/" in item:
            raise SystemExit(f"refusing to start: {item!r} is not a host allowlist entry")
        if item.count(":") == 1 and not item.startswith("["):
            host, _, port = item.partition(":")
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


def _log(entry: dict) -> None:
    entry["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    sys.stdout.write(json.dumps(entry, sort_keys=True) + "\n")
    sys.stdout.flush()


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

    def _decide(self, host: str, port: int, method: str) -> tuple[str, str | None]:
        allowed = self.server.allowed  # type: ignore[attr-defined]
        if (host.lower(), port) not in allowed:
            return "", f"{host}:{port} is not in this task's egress allowlist"
        return resolve_pinned(host, port)

    def _refuse(self, code: int, reason: str, host: str, port: int) -> None:
        _log({"decision": "deny", "host": host, "port": port, "reason": reason})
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

        if method.upper() == "CONNECT":
            host, _, port_text = target.partition(":")
            port = int(port_text or 443)
            address, reason = self._decide(host, port, "CONNECT")
            if reason:
                self._refuse(403, reason, host, port)
                return
            try:
                upstream = socket.create_connection((address, port), timeout=CONNECT_TIMEOUT)
            except OSError as exc:
                self._refuse(502, f"connect to {address}:{port} failed: {exc}", host, port)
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
        try:
            upstream = socket.create_connection((address, port), timeout=CONNECT_TIMEOUT)
        except OSError as exc:
            self._refuse(502, f"connect to {address}:{port} failed: {exc}", parts.hostname, port)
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
        _log({"decision": "allow" if answers else "deny", "dns": name, "qtype": qtype,
              "answers": len(answers),
              "reason": "" if answers else "no permitted address of this type"})
        sock.sendto(build_dns_response(query_id, question, answers, 0), self.client_address)


class DNSServer(socketserver.ThreadingUDPServer):
    daemon_threads = True
    allow_reuse_address = True


class Proxy(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    allowed = load_allowlist()
    server = Proxy(("0.0.0.0", LISTEN_PORT), Handler)
    server.allowed = allowed  # type: ignore[attr-defined]
    try:
        dns = DNSServer(("0.0.0.0", DNS_PORT), DNSHandler)
        dns.allowed = allowed  # type: ignore[attr-defined]
        threading.Thread(target=dns.serve_forever, daemon=True).start()
        _log({"event": "dns-start", "port": DNS_PORT})
    except OSError as exc:
        # Binding 53 needs NET_BIND_SERVICE; without it the proxy still proxies, and the log says
        # DNS is unavailable rather than leaving a tool to fail with "no address found for host".
        _log({"event": "dns-unavailable", "port": DNS_PORT, "error": str(exc)})
    _log({"event": "start", "port": LISTEN_PORT, "allowed": sorted(f"{h}:{p}" for h, p in allowed),
          "blocked_ranges": len(BLOCKED_V4) + len(BLOCKED_V6)})
    if not allowed:
        _log({"event": "warning",
              "detail": "allowlist is empty, so every request will be refused - deny by default"})
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
