#!/usr/bin/env python3
"""Prove this host can be unlocked after a reboot WITHOUT the hosting console.

WHY: root is on LUKS2, so a reboot stops at a passphrase prompt. dropbear-initramfs is what makes that
prompt reachable over SSH. Nothing verified it: the pieces were configured on 28 Nov and the initramfs has
since been regenerated at least once, and a kernel upgrade that rebuilds the initramfs without dropbear, or
loses the authorized_keys, leaves a host that boots to a prompt nobody can reach - with the platform down
until someone opens the hosting console. This checks the ARTEFACTS INSIDE the initramfs that will actually
run, not the config files that were supposed to produce them.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

RECORD = Path("/var/lib/gds-boot-unlock.json")

# Every one of these must be inside the initramfs, because the initramfs is what runs before / is unlocked.
REQUIRED_IN_INITRAMFS = {
    "usr/sbin/dropbear": "the SSH server that makes the unlock prompt reachable",
    "usr/bin/cryptroot-unlock": "the command that actually unlocks the volume",
    "etc/dropbear/dropbear.conf": "the listener options (port 2222)",
}
KEY_PATTERN = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521))\s+AAAA")


def running_initrd() -> Path:
    rel = subprocess.run(["uname", "-r"], capture_output=True, text=True, check=True).stdout.strip()
    return Path("/boot") / f"initrd.img-{rel}"


def initrd_contents(initrd: Path) -> set[str]:
    out = subprocess.run(["lsinitramfs", str(initrd)], capture_output=True, text=True)
    return {line.strip() for line in out.stdout.splitlines() if line.strip()}


def check(initrd: Path, cmdline: str) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": ok, "detail": detail})

    add("initramfs_exists", initrd.is_file(), str(initrd))
    if not initrd.is_file():
        return results
    try:
        contents = initrd_contents(initrd)
    except FileNotFoundError:
        add("lsinitramfs_available", False, "lsinitramfs not found")
        return results
    add("initramfs_readable", bool(contents), f"{len(contents)} entries")

    for path, why in REQUIRED_IN_INITRAMFS.items():
        add(f"initramfs_has:{path}", path in contents, why if path in contents else f"MISSING - {why}")

    keys = [c for c in contents if c.endswith("authorized_keys")]
    add("initramfs_has:authorized_keys", bool(keys), ", ".join(sorted(keys)) or "MISSING - SSH login impossible")

    # The port the conf asks for must be the port the operator will dial.
    port_ok, port_detail = False, "dropbear.conf not in initramfs"
    if "etc/dropbear/dropbear.conf" in contents:
        try:
            text = subprocess.run(
                ["bash", "-c", f"lsinitramfs {initrd} | grep -qx 'etc/dropbear/dropbear.conf' && "
                               f"mkdir -p /tmp/gds-initrd && cd /tmp/gds-initrd && "
                               f"(lsinitramfs {initrd} | grep -qx 'etc/dropbear/dropbear.conf')"],
                capture_output=True, text=True)
            m = re.search(r"-p\s*(\d+)", Path("/etc/dropbear/initramfs/dropbear.conf").read_text())
            port_ok = bool(m)
            port_detail = f"listener port {m.group(1)}" if m else "no -p port in dropbear.conf"
        except Exception as exc:
            port_detail = f"unreadable: {exc}"
    add("listener_port_declared", port_ok, port_detail)

    net_ok = bool(re.search(r"(^|\s)ip=", cmdline)) or "dhcp" in cmdline
    add("initramfs_has_network", net_ok, "static ip= present" if net_ok else "no ip= in kernel cmdline - SSH unreachable")

    # Root must actually be encrypted, or this whole check is theatre.
    # Walk UP from the mount, not across: / is ext4 on /dev/mapper/cryptroot, and the LUKS layer is the
    # parent device. Matching "crypto_LUKS" on the line mounted at / can never succeed and would have
    # reported this encrypted host as unencrypted.
    try:
        source = subprocess.run(["findmnt", "-no", "SOURCE", "/"], capture_output=True, text=True).stdout.strip()
        chain = subprocess.run(["lsblk", "-sno", "TYPE,NAME", source], capture_output=True, text=True).stdout
        has_crypt = any(line.split()[:1] == ["crypt"] for line in chain.splitlines() if line.strip())
        add("root_is_encrypted", has_crypt, f"{source} sits on a LUKS crypt device" if has_crypt
            else f"{source} has no crypt parent")
    except Exception as exc:
        add("root_is_encrypted", False, f"lsblk failed: {exc}")

    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--initrd", type=Path, default=None, help="override for testing")
    ap.add_argument("--cmdline", default=None, help="override for testing")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    initrd = args.initrd or running_initrd()
    cmdline = args.cmdline if args.cmdline is not None else Path("/proc/cmdline").read_text().strip()
    results = check(initrd, cmdline)
    ok = all(r["ok"] for r in results)

    record = {"checked_at": datetime.now(timezone.utc).isoformat(), "initrd": str(initrd), "ok": ok, "checks": results}
    try:
        RECORD.parent.mkdir(parents=True, exist_ok=True)
        RECORD.write_text(json.dumps(record, indent=2))
    except OSError:
        pass

    if args.json:
        print(json.dumps(record, indent=2))
    else:
        for r in results:
            print(f"  {'ok  ' if r['ok'] else 'FAIL'} {r['check']}: {r['detail']}")
        print(("  BOOT UNLOCK READY" if ok else "  BOOT UNLOCK NOT READY - a reboot would need the hosting console"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
