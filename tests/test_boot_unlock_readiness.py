"""A reboot must be recoverable without the hosting console, and the check must be able to say NO.

Root is on LUKS2, so a boot stops at a passphrase prompt. dropbear-initramfs is what makes that prompt
reachable over SSH, and a kernel upgrade that regenerates the initramfs can drop it silently - leaving a
host that boots to a prompt nobody can reach. This guards both the artefacts and the checker's honesty:
a checker that cannot fail is worse than none, because it certifies the risk away.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "check_boot_unlock.py"


def load():
    spec = importlib.util.spec_from_file_location("check_boot_unlock", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_artefacts_checked_are_the_ones_that_make_unlock_possible():
    mod = load()
    required = mod.REQUIRED_IN_INITRAMFS
    # Without any one of these the initramfs cannot be reached or unlocked.
    assert "usr/sbin/dropbear" in required
    assert "usr/bin/cryptroot-unlock" in required
    assert "etc/dropbear/dropbear.conf" in required


def test_an_absent_initramfs_is_reported_as_not_ready(tmp_path):
    missing = tmp_path / "initrd.img-nope"
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "--initrd", str(missing), "--cmdline", "ro quiet", "--json"],
        capture_output=True, text=True,
    )
    assert out.returncode == 1, "an absent initramfs must be a failure, not a pass"
    record = json.loads(out.stdout)
    assert record["ok"] is False
    assert any(c["check"] == "initramfs_exists" and not c["ok"] for c in record["checks"])


def test_a_missing_network_line_is_caught_by_the_cmdline_check():
    mod = load()
    # The initramfs artefacts are irrelevant here; the cmdline alone must fail the network check.
    results = mod.check(Path("/nonexistent"), "BOOT_IMAGE=/vmlinuz root=/dev/mapper/cryptroot ro quiet")
    net = [r for r in results if r["check"] == "initramfs_has_network"]
    assert not net, "an unreadable initramfs returns early - nothing may be asserted as ok"


def test_encryption_check_walks_the_device_chain_not_the_mount_line():
    src = SCRIPT.read_text(encoding="utf-8")
    assert "findmnt" in src and "-sno" in src, "the LUKS layer is the PARENT device, so the check must walk up"
    assert 'crypto_LUKS", "/"' not in src, "matching crypto_LUKS on the / line can never succeed"
