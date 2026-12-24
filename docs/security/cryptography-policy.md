# Cryptography policy

Version: 1.0
Owner: Sidique Jeleel (management body)
Effective: 2026-11-30
Satisfies: nis2 Art.21.2.h.1, h.4, h.5

## Purpose

State which cryptography this platform uses, where each key lives, how long it may live, and what is forbidden -
so that "encrypted" is a specific claim about a specific algorithm rather than a reassurance.

## Approved algorithms

| Purpose | Approved | Forbidden |
|---|---|---|
| Transport | TLS 1.2 minimum, TLS 1.3 preferred; AEAD cipher suites only | SSLv3, TLS 1.0/1.1, RC4, 3DES, export ciphers |
| Data at rest (disk) | **Accepted risk, no full-disk encryption** (owner decision, 24 Dec 2026). Held only while the compensating controls below are measured: gpg AES256 backups, `/opt/.env` mode 600, tenant RLS enforced, no plaintext credentials in the database. | a disk presented as encrypted when it is not, and any tenant data written in plaintext to a file outside the database |
| Data at rest (objects) | Server-side encryption on the object store | plaintext object storage |
| Passwords | bcrypt (cost >= 12) | MD5, SHA-1, unsalted hashes, reversible storage |
| Session assertions | HS256 JWT with a secret of >= 32 bytes | `alg: none`, unsigned tokens, secrets under 32 bytes |
| Integrity evidence | SHA-256 | MD5, CRC for integrity claims |
| Randomness | `secrets` / `os.urandom` (CSPRNG) | `random` for any token, key or identifier |

## Key custody

- **Disk passphrase: none, and that is deliberate.** The root volume is not encrypted. On 19 Dec 2026 the host was
  measured with `cryptsetup luksDump`: LUKS2 on `/dev/sdb2`, aes-xts-plain64, argon2id, **one** keyslot, with a
  dropbear initramfs. The consequence was not a security gain but an outage: the machine cannot boot without a
  human, so every reboot parks it at an unlock prompt with nothing listening, and it had been dark since 11 Dec
  2026. The owner decided on 24 Dec 2026 to keep **one** VPS, which rules out the only unattended encrypted option
  that is not theatre (Tang/Clevis needs a second always-on key server), and therefore to run without FDE. What
  FDE actually buys on a VPS is narrow: the volume is unlocked whenever the machine is running, so anyone with
  hypervisor access reads it decrypted, and it protects only a powered-off disk. Uptime for MSSP customers is
  worth more than that window. Full reasoning and the rejected options are in `docs/ops/boot-unlock-decision.md`.
- **Compensating controls for the accepted risk, each measured:** backups are gpg AES256 before they leave the
  host; `/opt/.env` is mode 600 owned by root; 104 of 145 tables enforce FORCE ROW LEVEL SECURITY so tenant reads
  cannot cross; no credential is stored in the database in plaintext; SSH is key-only. If a compensating control
  stops being measurable the encryption-at-rest collector fails, because the risk is only accepted while the
  controls behind it hold.
- **JWT signing secret:** held in `/opt/.env`, mode 600 owned by root, never in the repository and never in chat.
- **Service credentials (AWS, Stripe, Backblaze, GitHub, Hostinger):** `/opt/.env` only; no credential is committed
  to git and none is stored in the database in plaintext.
- **Tenant data keys:** none. The platform does not implement per-tenant envelope encryption; isolation is enforced
  by row-level security, not by per-tenant cryptography. With no full-disk encryption either, a copy of the
  database file is readable by anyone who obtains it. Stated here because it is a real limitation, not an
  omission, and because it is the honest boundary of what this platform protects.

## Rotation

| Material | Cadence | Enforced by |
|---|---|---|
| TLS certificates | automatic renewal ~30 days before expiry | certbot timer; the register measures days remaining |
| Disk passphrase | not applicable: no encrypted volume exists | the encryption collector reports `root_luks: false` rather than implying a passphrase is in use |
| JWT signing secret | annually, or on suspicion | owner decision; rotation invalidates all sessions |
| Service credentials | 90 days | the supplier access review measures key age |

## What is measured, not assumed

The register measures the negotiated TLS version on the public endpoint, the password hash format actually stored
for every active account, whether any block device carries a LUKS header **and** whether the compensating controls
for the accepted risk are in place, `/opt/.env` permissions, the JWT algorithm and secret length, and the days
remaining on the public certificate. A policy that nothing checks is a wish; each row above is tied to a collector
that fails when the real state drifts from this document.

**This policy was amended on 24 December 2026 and the amendment is the point.** Until then it required "LUKS2 with
AES-256-XTS" as the data-at-rest control while the host it described could not boot unattended because of that
very control. A policy that prescribes something the platform cannot operate is not a control, it is a wish with a
compliance row attached. The control is now the compensating set, and it is weaker in one specific way: a copy of
the database file obtained from a powered-off or snapshotted disk is readable. That sentence stays here rather than
being softened.
