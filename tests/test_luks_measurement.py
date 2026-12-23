"""The encryption-at-rest collector measured a device it had guessed, not the encrypted one.

`chk_key_management` ran `cryptsetup luksDump /dev/sda2`, and `chk_encryption_at_rest` named /dev/sda1 in its own
failure message. Measured on srv1869692 on 19 Dec 2026 from Hostinger recovery mode: the encrypted root is
/dev/sdb2 (198.9GB, aes-xts-plain64, argon2id, ONE keyslot) with a dropbear-enabled initramfs. So on the real host
the keyslot collector inspected a device that is not the encrypted volume, raised, and reported "the encrypted
volume has no usable keyslot" - a compliance failure on a host whose disk is encrypted. It also contradicted
docs/security/cryptography-policy.md, which states LUKS2/AES-256-XTS and one live keyslot.

A register row that reports a failure it did not measure is worse than one that reports nothing: it sends an
operator to re-key a healthy disk. The device is now discovered from lsblk and named in the evidence.
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "assess_compliance.py"


@pytest.fixture(scope="module")
def compliance():
    spec = importlib.util.spec_from_file_location("gds_assess_compliance", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LSBLK_REAL = """sda
sda1 ext4
sdb
sdb1 vfat
sdb2 crypto_LUKS
sdb3 ext4
sr0
"""


def test_the_encrypted_device_is_discovered_not_assumed(compliance):
    assert compliance.luks_devices_from(LSBLK_REAL) == ["/dev/sdb2"]


def test_a_device_with_no_filesystem_type_is_not_a_device(compliance):
    """lsblk -rno NAME,FSTYPE emits a bare name for a disk with no fs type. Reading that line as a device would
    produce /dev/sda and a cryptsetup call against a whole disk."""
    devices = compliance.luks_devices_from(LSBLK_REAL)
    assert "/dev/sda" not in devices
    assert "/dev/sr0" not in devices


def test_several_luks_devices_are_all_reported(compliance):
    listing = "sdb2 crypto_LUKS\nnvme0n1p3 crypto_LUKS\n"
    assert compliance.luks_devices_from(listing) == ["/dev/sdb2", "/dev/nvme0n1p3"]


def test_no_luks_device_yields_an_empty_list_not_an_error(compliance):
    assert compliance.luks_devices_from("sda1 ext4\nsda2 swap\n") == []
    assert compliance.luks_devices_from("") == []


def test_only_the_keyslot_section_is_counted(compliance):
    """Tokens and Digests also number their entries. Counting every "N:" line reported 3 live keyslots on a volume
    with exactly 1, which would hide a stale slot - a second passphrase that still opens the disk."""
    dump = """LUKS header information
Version:        2
Keyslots:
  0: luks2
        Key:        512 bits
Tokens:
  0: systemd-tpm2
Digests:
  0: pbkdf2
"""
    assert compliance.luks_keyslots(dump) == 1


def test_two_keyslots_are_counted_as_two(compliance):
    dump = "Keyslots:\n  0: luks2\n  1: luks2\nTokens:\n  0: x\n"
    assert compliance.luks_keyslots(dump) == 2


def test_an_empty_dump_counts_zero(compliance):
    assert compliance.luks_keyslots("") == 0


def test_the_collector_does_not_hardcode_a_device_name():
    """The defect was a guessed device. Read the call, not the prose around it.

    An earlier version of this guard matched the device name in the explanatory docstring and failed on its own
    comment - the same trap as a guard anchored on a string that also appears in a note about the fix. So this
    walks the syntax tree and asserts the argument passed to cryptsetup is a NAME, not a string literal.
    """
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        first = node.args[0] if node.args else None
        if not isinstance(first, (ast.List, ast.Tuple)):
            continue
        literals = [e.value for e in first.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        if "cryptsetup" not in literals:
            continue
        checked += 1
        # ["cryptsetup", "luksDump", device] - the device is the LAST element, after the subcommand.
        arg = first.elts[-1] if first.elts else None
        assert isinstance(arg, ast.Name), (
            f"cryptsetup is called with a hardcoded argument {ast.dump(arg) if arg else None}; "
            "the device must come from luks_devices_from()"
        )
    assert checked == 1, f"expected exactly one cryptsetup call site, found {checked}"
