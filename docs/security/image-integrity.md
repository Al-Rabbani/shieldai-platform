# Image integrity: what is signed, and what is not

**Control:** NIST CSF ID.RA-09 — the authenticity and integrity of hardware and software are assessed prior to
acquisition and use.
**Implemented:** 1 December 2026. **Verified by:** `scripts/ops/verify_image_signatures.py`, daily at 05:40.

## The problem this solves

Five containers run on this host: `qdrant`, `temporal`, `neo4j`, `nats` and `seaweedfs`. They are pulled by tag
(`nats:latest`, `chrislusf/seaweedfs:latest`), and a tag is not an identity. It is a pointer that can resolve to
different content tomorrow. Nothing on the host recorded which content was actually approved, so a substituted image
under the same tag would have run unremarked.

## What is signed

Each running container's **identity** is signed with a cosign key held on the host:

```
<image reference> <image digest>          e.g.  nats:latest sha256:4b83414183aa...
```

The digest is the content. Signing it means an image swapped under the same tag fails verification, which is the only
part of this that is enforceable.

- Private key: `/etc/gds/image-signing/cosign.key`, mode 600, passphrase in `/opt/.env` as `COSIGN_PASSWORD`.
- Public key: versioned at `config/image-signing/cosign.pub`. If the verifier itself is not in the repository it cannot
  be audited, and the collector fails when that file is missing.
- Approvals: `/var/lib/gds-image-approvals/`, one `.id`, `.bundle` and `.meta` per image.
- Result record: `/var/lib/gds-image-signatures.json`, read by the collector.

## What this does NOT prove

**It does not verify a signature from the image publisher.** These images come from Docker Hub by tag and the
registries offer no verifiable publisher signature for them, so an upstream signature cannot be checked even in
principle. Approval here is the platform's own, recorded against an exact digest.

This is a real limitation, not a formality. It means:

- A compromised upstream image would be signed by us, because we approved what we pulled. The signature proves the
  image has not changed **since approval**, not that it was trustworthy **at approval**.
- The compensating control for the gap is the SBOM and the container vulnerability scan, not this signature.
- Transparency-log verification is skipped (`--insecure-ignore-tlog`) because this host has no Rekor access. There is
  no external witness to the signing event, so a re-signed digest would not be detectable by a third party.

## What fails the control

The collector fails on any of: an image whose digest differs from the one approved; a running image with no valid
signature; a public key that is not versioned in the repository; a record older than 26 hours; a record that covers no
containers at all. A missing record is `not_tested`, never a pass.

## Operating it

```
# after a deliberate image change
set -a; . /opt/.env; set +a
/opt/gds-os/apps/api/venv/bin/python /opt/gds-os/scripts/ops/verify_image_signatures.py --approve

# verification (also runs daily)
/opt/gds-os/apps/api/venv/bin/python /opt/gds-os/scripts/ops/verify_image_signatures.py
```

Re-approving is the moment a human decides the new digest is acceptable. It should never be run to clear a red
verification without knowing why the digest changed.
