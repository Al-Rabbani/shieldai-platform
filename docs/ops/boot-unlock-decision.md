# How the disk unlocks at boot — the decision, and what it costs

**DECIDED 24 December 2026: no full-disk encryption on the root, one VPS only.** The owner's instruction to
maintain a single VPS removes option D (Tang/Clevis), which needs a second always-on key server, and the measured
absence of a vTPM removes option C. That leaves A (manual prompt), B (keyfile, rejected as theatre) and E (no
FDE). **E is taken**, with the compensating controls in `docs/security/cryptography-policy.md` measured by the
encryption-at-rest collector, and the policy amended so it no longer claims LUKS2 as a control the platform cannot
operate. The options below are kept because the reasoning is what makes the decision reviewable.

## The measured starting point

From Hostinger recovery mode on srv1869692, 19 Dec 2026:

- root filesystem on **LUKS2 `/dev/sdb2`**, 198.9GB, `aes-xts-plain64`, `argon2id`, **one active keyslot**
- a **dropbear-enabled initramfs**: the host waits for an SSH connection on port 22 *before* the root filesystem
  exists, and asks for the passphrase
- the NIC is configured by `deploy/initramfs/00-gds-net`, added because on 27 Nov the initramfs came up with no
  address at all and the machine was unreachable until it was unlocked from the console

Consequence, and it is not theoretical: **the host cannot boot unattended.** Any reboot parks it at that prompt with
every service down. Cloudflare answers 522, Hostinger's API still reports `state=running`, and CPU sits near 0%, so
the control plane says healthy while the box is dead. It has been dark since 11 Dec.

## The options

| | Unlocks without a human | Protects the disk if the host is stolen | Cost / what it breaks |
|---|---|---|---|
| **A. Manual dropbear prompt** (today) | **No** | Yes | Every reboot needs a person with the passphrase, on port 22, in the initramfs. Unacceptable for a 24/7 MSSP platform. |
| **B. Keyfile on a second volume on the same disk** | Yes | **No** | The key travels with the disk it unlocks. This is encryption theatre: it looks encrypted in `lsblk` and opens for anyone who takes the box. **Do not do this.** |
| **C. TPM2 slot** (`systemd-cryptenroll --tpm2-device=auto`) | Yes | Yes, for a disk removed from the host | Bound to this host's TPM and measured boot state. **Must be verified: whether Hostinger KVM 4 exposes a vTPM at all.** A kernel or firmware update can change the PCRs and break the unseal, so the passphrase slot must be kept. |
| **D. Tang / Clevis (network-bound)** | Yes, if Tang is up | Partly | Needs a **second always-on server** to serve the key. If Tang is unreachable at boot the host stays locked, so the outage moves rather than disappears, and the platform now has two single points of failure. |
| **E. No full-disk encryption** | Yes | **No** | Tenant data sits in Postgres with no disk-level protection. Contradicts `docs/security/cryptography-policy.md`, which requires LUKS2/AES-256-XTS. |

## Recommendation

**C, with the passphrase keyslot retained**, and only after one check that I cannot make from here: whether the KVM
plan provides a vTPM. If it does not, **A with an explicit on-call obligation and a written unlock procedure**, and
the platform is described honestly as requiring a human at every boot — because B is a false sense of security, D
adds a second point of failure, and E trades away a control the cryptography policy claims.

Two things that follow from C and must be written down with it:

1. **The keyslot count changes from 1 to 2**, and that is not a stale slot. `scripts/ops/assess_compliance.py`
   counts keyslots on every `crypto_LUKS` device it discovers, and `docs/security/cryptography-policy.md` says
   retired slots are destroyed — so the register will report 2 from the day the TPM slot is enrolled. The policy
   line needs updating in the same change, or the register will read as a drift.
2. **A header backup taken before enrolment cannot unlock a volume after it.** Keep the pre-enrolment header backup
   off-system, and take a fresh one after.

## What is not known from here

- **Whether a vTPM exists on srv1869692.** This decides between C and A and nothing in the repository can answer it.
- **Whether the initramfs currently holds a second keyslot.** The measurement counted one; the cryptography policy
  says one; the collector, until 23 Dec 2026, was reading the wrong device, so its past readings are worthless.
- **Whether the 11 Dec shutdown was a reboot that parked at the prompt.** It is consistent with the evidence (clean
  PostgreSQL shutdown, host unreachable, control plane reporting running) but it has not been proven.
