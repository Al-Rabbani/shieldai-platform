#!/usr/bin/env python3
"""Measure the host's actual network communication and compare it to the authorised map (CSF ID.AM-03).

WHAT THIS ENFORCES. The authorised map lives in the network_flows table. This script reads what is ACTUALLY listening
and what the code actually calls, and reports the difference. A listening socket that is not in the map is an
unauthorised flow and fails the control - which is the only way a map has any force. A map generated from whatever
happens to be running would authorise everything and enforce nothing.

OUTBOUND IS DERIVED, NOT ASSUMED. Egress destinations are extracted from the repository's own source and configuration
(https:// hosts the code calls), so the egress inventory is evidence of what the platform talks to rather than a list
somebody remembered to write down.

Run with --apply to write the measurement; without it nothing is changed on disk.
"""
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

TENANT = "2ec10dd0-e48e-4043-8c88-5998ba5e23b0"
REPO = Path("/opt/gds-os")
RECORD = Path("/var/lib/gds-network-map.json")

# Hosts that appear in source but are documentation or example references, not runtime dependencies.
IGNORE_HOSTS = {
    "www.w3.org", "schema.org", "json-schema.org", "swagger.io", "example.com", "localhost",
    "www.apache.org", "opensource.org", "spdx.org", "creativecommons.org", "semver.org",
}


def sh(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=120)


def psql(sql):
    r = subprocess.run(["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAF|", "-v", "ON_ERROR_STOP=1", "-f", "-"],
                       input=sql, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:300])
    return r.stdout.strip()


_UFW_CACHE: set[int] | None = None


def ufw_allowed() -> set[int]:
    """Ports the host firewall admits from anywhere. Cached: the map runs once per assessment."""
    global _UFW_CACHE
    if _UFW_CACHE is not None:
        return _UFW_CACHE
    ports: set[int] = set()
    r = sh(["sudo", "ufw", "status"])
    for line in (r.stdout or "").splitlines():
        m = re.match(r"^(\d+)/tcp\s+ALLOW\s+Anywhere", line.strip())
        if m:
            ports.add(int(m.group(1)))
    _UFW_CACHE = ports
    return ports


def authorised() -> list[dict]:
    out = psql(f"""
        SELECT flow_ref || '|' || direction || '|' || protocol || '|' || coalesce(bind_address, '') || '|' ||
               coalesce(port::text, '') || '|' || coalesce(remote_host, '') || '|' || service || '|' || exposure
          FROM network_flows WHERE tenant_id = '{TENANT}' AND status = 'active'
         ORDER BY direction, port;""")
    rows = []
    for line in out.splitlines():
        f = line.split("|")
        if len(f) < 8:
            continue
        rows.append({"flow_ref": f[0], "direction": f[1], "protocol": f[2], "bind_address": f[3],
                     "port": int(f[4]) if f[4].isdigit() else None, "remote_host": f[5],
                     "service": f[6], "exposure": f[7]})
    return rows


def listeners() -> list[dict]:
    """Actual listening TCP sockets, with the process holding each one."""
    r = sh(["sudo", "ss", "-tlnp"])
    if r.returncode != 0:
        raise RuntimeError(f"ss failed: {r.stderr[:160]}")
    found = {}
    for line in (r.stdout or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        local = parts[3]
        proc = ""
        m = re.search(r'users:\(\("([^"]+)"', line)
        if m:
            proc = m.group(1)
        host, _, port_s = local.rpartition(":")
        # systemd-resolved binds "127.0.0.53%lo"; the %interface suffix is not part of the address.
        host = host.split("%")[0]
        if not port_s.isdigit():
            continue
        port = int(port_s)
        key = (host, port)
        if key in found:
            continue
        found[key] = {"bind_address": host, "port": port, "process": proc}
    return list(found.values())


def egress_from_source() -> dict[str, str]:
    """Destinations the code actually calls, with one source file as evidence for each."""
    hosts: dict[str, str] = {}
    pattern = re.compile(r"https://([a-zA-Z0-9][a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})")
    # Runtime code only. A first pass swept the whole repository and returned 118 "destinations", nearly all of them
    # documentation links inside installed package metadata under apps/api/venv - an egress inventory that is mostly
    # readthedocs is worse than none, because it hides the handful of hosts the platform actually calls.
    roots = [REPO / "apps/api/gds_api", REPO / "scripts", REPO / "config", REPO / "deploy"]
    files = [p for root in roots if root.exists() for p in root.rglob("*")]
    for path in files:
        if not path.is_file() or path.suffix not in {".py", ".sh", ".conf", ".json", ".yaml", ".yml"}:
            continue
        if any(part in {".git", "node_modules", "venv", "__pycache__", "dist", "build", "site-packages"} for part in path.parts):
            continue
        try:
            if path.stat().st_size > 400_000:
                continue
            text = path.read_text(errors="ignore")
        except Exception:
            continue
        for host in pattern.findall(text):
            h = host.lower()
            if h in IGNORE_HOSTS or h.endswith(".local"):
                continue
            hosts.setdefault(h, str(path.relative_to(REPO)))
    return hosts


def measure(apply: bool) -> dict:
    auth = authorised()
    inbound_auth = {(a["bind_address"], a["port"]): a for a in auth if a["direction"] == "inbound"}
    egress_auth = {a["remote_host"].lower(): a for a in auth if a["direction"] == "outbound" and a["remote_host"]}

    measured = listeners()
    unauthorised, matched = [], []
    for l in measured:
        # [::1]:5432 is the same service as 127.0.0.1:5432, and a map that lists one must accept the other.
        if l["bind_address"] in ("::1", "[::1]", "::ffff:127.0.0.1"):
            l["bind_address"] = "127.0.0.1"
        key = (l["bind_address"], l["port"])
        # A listener bound to a wildcard or a specific address matches an authorisation for either form.
        entry = inbound_auth.get(key) or inbound_auth.get(("*", l["port"])) or inbound_auth.get(("0.0.0.0", l["port"]))
        if not entry:
            for (bind, port), a in inbound_auth.items():
                if port == l["port"] and (bind in ("*", "0.0.0.0", l["bind_address"]) or
                                          l["bind_address"] in ("*", "0.0.0.0")):
                    entry = a
                    break
        if entry:
            if l["bind_address"] in ("*", "0.0.0.0"):
                # A wildcard bind is reachable from outside only if the firewall admits the port. Calling every
                # wildcard listener "public" overstates exposure; calling it loopback would hide a real one.
                exposure = "public" if l["port"] in ufw_allowed() else "firewalled"
            else:
                exposure = "loopback"
            matched.append({**l, "flow_ref": entry["flow_ref"], "service": entry["service"], "exposure": exposure})
        else:
            unauthorised.append(l)

    public = [m for m in matched if m["exposure"] == "public"]
    absent = [a["flow_ref"] for (bind, port), a in inbound_auth.items()
              if not any(m["port"] == port for m in measured)]

    egress_measured = egress_from_source()
    egress_unlisted = sorted(h for h in egress_measured if h not in egress_auth)
    egress_documented = sorted(h for h in egress_measured if h in egress_auth)

    record = {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "authorised_inbound": len(inbound_auth),
        "listening": len(measured),
        "matched": len(matched),
        "unauthorised": unauthorised,
        "public_listeners": [{"port": m["port"], "service": m["service"]} for m in public],
        "firewalled_wildcard_listeners": [{"port": m["port"], "service": m["service"]}
                                          for m in matched if m["exposure"] == "firewalled"],
        "authorised_but_absent": absent,
        "egress_observed": len(egress_measured),
        "egress_documented": egress_documented,
        "egress_unlisted": {h: egress_measured[h] for h in egress_unlisted},
    }
    if apply:
        RECORD.write_text(json.dumps(record, indent=2) + "\n")
    return record


def main() -> int:
    apply = "--apply" in sys.argv
    rec = measure(apply)
    print(f"network map: {rec['listening']} listening, {rec['matched']} authorised, "
          f"{len(rec['unauthorised'])} unauthorised, {len(rec['public_listeners'])} public; "
          f"egress {rec['egress_observed']} observed / {len(rec['egress_documented'])} documented / "
          f"{len(rec['egress_unlisted'])} unlisted")
    for u in rec["unauthorised"]:
        print(f"  UNAUTHORISED {u['bind_address']}:{u['port']} {u['process']}")
    for h, src in list(rec["egress_unlisted"].items())[:12]:
        print(f"  UNLISTED EGRESS {h} (called from {src})")
    if rec["authorised_but_absent"]:
        print(f"  authorised but not currently listening: {', '.join(rec['authorised_but_absent'])}")
    return 0 if not rec["unauthorised"] else 1


if __name__ == "__main__":
    sys.exit(main())
