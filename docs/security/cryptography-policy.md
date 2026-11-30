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
| Data at rest (disk) | LUKS2 with AES-256-XTS | unencrypted block devices holding tenant data |
| Data at rest (objects) | Server-side encryption on the object store | plaintext object storage |
| Passwords | bcrypt (cost >= 12) | MD5, SHA-1, unsalted hashes, reversible storage |
| Session assertions | HS256 JWT with a secret of >= 32 bytes | `alg: none`, unsigned tokens, secrets under 32 bytes |
| Integrity evidence | SHA-256 | MD5, CRC for integrity claims |
| Randomness | `secrets` / `os.urandom` (CSPRNG) | `random` for any token, key or identifier |

## Key custody

- **LUKS passphrase (disk encryption):** held by the owner in a physical notebook and in the platform vault. One
  keyslot is active; retired slots are destroyed and old header backups shredded. A current header backup is kept
  off the running system so a corrupted header is recoverable.
- **JWT signing secret:** held in `/opt/.env`, mode 600 owned by root, never in the repository and never in chat.
- **Service credentials (AWS, Stripe, Backblaze, GitHub, Hostinger):** `/opt/.env` only; no credential is committed
  to git and none is stored in the database in plaintext.
- **Tenant data keys:** none. The platform does not implement per-tenant envelope encryption; isolation is enforced
  by row-level security and disk encryption. Stated here because it is a real limitation, not an omission.

## Rotation

| Material | Cadence | Enforced by |
|---|---|---|
| TLS certificates | automatic renewal ~30 days before expiry | certbot timer; the register measures days remaining |
| LUKS passphrase | on suspicion of exposure, or annually | owner decision; keyslot count is measured |
| JWT signing secret | annually, or on suspicion | owner decision; rotation invalidates all sessions |
| Service credentials | 90 days | the supplier access review measures key age |

## What is measured, not assumed

The register measures the negotiated TLS version on the public endpoint, the password hash format actually stored
for every active account, the number of live LUKS keyslots, `/opt/.env` permissions, the JWT algorithm and secret
length, and the days remaining on the public certificate. A policy that nothing checks is a wish; each row above is
tied to a collector that fails when the real state drifts from this document.
