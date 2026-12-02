#!/usr/bin/env python3
"""Verify that every image running on this host is signed and unchanged since it was approved (CSF ID.RA-09).

WHAT THIS PROVES AND WHAT IT DOES NOT. It proves that each running container's image identity - the reference plus
the local image digest - carries a valid signature made by this platform's own key, and that the digest has not
changed since that signature was made. It does NOT verify a signature from the image publisher: these images are
pulled by tag from Docker Hub and the registries do not offer verifiable signatures for them, so a signature from
upstream cannot be checked even in principle. Approval here is ours, recorded against an exact digest, which is the
part that can be enforced.

WHY A DIGEST AND NOT A TAG. `nats:latest` is not an identity: it is a pointer that can resolve to different content
tomorrow. The digest is the content. Signing the digest means an image swapped under the same tag fails verification,
which is the whole point.

MODES
  --approve   sign the identity of every running container, recording it as approved
  (default)   verify every running container against its recorded approval and write the result

The private key lives at /etc/gds/image-signing/cosign.key (mode 600) with its passphrase in /opt/.env; the public
key is versioned in the repository at config/image-signing/cosign.pub so the thing that verifies is auditable.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

KEY = Path("/etc/gds/image-signing/cosign.key")
APPROVALS = Path("/var/lib/gds-image-approvals")
PUB_IN_REPO = Path("/opt/gds-os/config/image-signing/cosign.pub")
PUB_LIVE = Path("/etc/gds/image-signing/cosign.pub")
RECORD = Path("/var/lib/gds-image-signatures.json")
COSIGN = "/usr/local/bin/cosign"


def sh(args: list[str], env: dict | None = None) -> tuple[int, str, str]:
    r = subprocess.run(args, capture_output=True, text=True, timeout=120, env=env)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def running_containers() -> list[tuple[str, str, str]]:
    """(container name, image reference, image digest) for every running container."""
    # The image REFERENCE comes from the container's own config, not from `docker ps`. ps prints whatever reference
    # docker resolves for display, and for a container whose tag has since been re-pointed that is a bare image ID
    # (seaweedfs reported as "7ca46aeae2f2"), so the approval recorded against "chrislusf/seaweedfs:latest" could never
    # be found and a correctly signed image read as "no recorded approval". Config.Image is the reference the container
    # was actually started from, which is the thing an approval is about; the digest beside it pins the content.
    rc, out, err = sh(["docker", "ps", "--format", "{{.Names}}"])
    if rc != 0:
        raise RuntimeError(f"docker ps failed: {err[:200]}")
    found = []
    for line in out.splitlines():
        name = line.strip()
        if not name:
            continue
        rc2, cfg, err2 = sh(["docker", "inspect", "--format",
                             "{{.Config.Image}}\t{{.Image}}", name])
        if rc2 != 0:
            raise RuntimeError(f"cannot inspect {name}: {err2[:160]}")
        image, _, digest = cfg.strip().partition("\t")
        if not image or not digest:
            raise RuntimeError(f"cannot resolve image for {name}: {cfg[:120]!r}")
        found.append((name, image.strip(), digest.strip()))
    return found


def identity(image: str, digest: str) -> bytes:
    """The exact bytes that are signed. One line, no whitespace variance, so verification is byte-identical."""
    return f"{image} {digest}".encode()


def safe_name(image: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in image)


def cosign_env() -> dict:
    env = dict(os.environ)
    pw = env.get("COSIGN_PASSWORD", "")
    if not pw:
        for line in Path("/opt/.env").read_text().splitlines():
            if line.startswith("COSIGN_PASSWORD="):
                pw = line.split("=", 1)[1].strip()
    if not pw:
        raise RuntimeError("COSIGN_PASSWORD is not set and not found in /opt/.env")
    env["COSIGN_PASSWORD"] = pw
    return env


def approve(containers) -> dict:
    APPROVALS.mkdir(parents=True, exist_ok=True)
    env = cosign_env()
    signed = 0
    for _name, image, digest in containers:
        base = APPROVALS / safe_name(image)
        base.with_suffix(".id").write_bytes(identity(image, digest))
        rc, _out, err = sh([COSIGN, "sign-blob", "--yes", "--key", str(KEY),
                            "--bundle", str(base.with_suffix(".bundle")), str(base.with_suffix(".id"))], env=env)
        if rc != 0:
            raise RuntimeError(f"signing {image} failed: {err[:200]}")
        base.with_suffix(".meta").write_text(json.dumps({
            "image": image, "digest": digest,
            "signed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }, indent=2) + "\n")
        signed += 1
    return {"signed": signed}


def verify(containers) -> dict:
    PUB_LIVE.parent.mkdir(parents=True, exist_ok=True)
    pub_source = PUB_IN_REPO if PUB_IN_REPO.exists() else PUB_LIVE
    if pub_source.exists():
        PUB_LIVE.write_bytes(pub_source.read_bytes())

    verified, unverified, mismatched, details = 0, 0, 0, []
    for name, image, digest in containers:
        base = APPROVALS / safe_name(image)
        id_file, bundle = base.with_suffix(".id"), base.with_suffix(".bundle")
        meta_file = base.with_suffix(".meta")
        if not (id_file.exists() and bundle.exists() and meta_file.exists()):
            unverified += 1
            details.append({"container": name, "image": image, "state": "no recorded approval"})
            continue
        recorded = json.loads(meta_file.read_text())
        if recorded.get("digest") != digest:
            # Same tag, different content: the signature is valid for what was approved, not for what is running.
            mismatched += 1
            details.append({"container": name, "image": image, "state": "digest changed since approval",
                            "approved_digest": recorded.get("digest"), "running_digest": digest})
            continue
        current = identity(image, digest)
        if current != id_file.read_bytes():
            mismatched += 1
            details.append({"container": name, "image": image, "state": "signed bytes do not match identity"})
            continue
        rc, _out, _err = sh([COSIGN, "verify-blob", "--key", str(PUB_LIVE), "--bundle", str(bundle),
                             "--insecure-ignore-tlog", str(id_file)])
        if rc != 0:
            unverified += 1
            details.append({"container": name, "image": image, "state": "signature does not verify"})
            continue
        verified += 1
        details.append({"container": name, "image": image, "state": "verified", "digest": digest})

    newest = None
    stamps = []
    for meta in APPROVALS.glob("*.meta"):
        try:
            stamps.append(json.loads(meta.read_text()).get("signed_at", ""))
        except Exception:
            continue
    stamps = sorted(s for s in stamps if s)
    newest = stamps[-1] if stamps else None

    record = {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "containers": len(containers),
        "verified": verified,
        "unverified": unverified,
        "mismatched": mismatched,
        "newest_approval": newest,
        "public_key_in_repo": PUB_IN_REPO.exists(),
        "public_key_sha256": subprocess.run(["sha256sum", str(PUB_LIVE)], capture_output=True, text=True
                                            ).stdout.split()[0] if PUB_LIVE.exists() else None,
        "details": details,
        "limitation": ("Signatures are made by this platform's own key against an exact image digest. Publisher "
                       "signatures are not verifiable for images pulled by tag from Docker Hub."),
    }
    RECORD.write_text(json.dumps(record, indent=2) + "\n")
    return record


def main() -> int:
    apply = "--approve" in sys.argv
    containers = running_containers()
    if apply:
        result = approve(containers)
        print(f"approved: signed {result['signed']} running image(s)")
        return 0
    record = verify(containers)
    print(f"verify: {record['verified']} verified, {record['unverified']} unverified, "
          f"{record['mismatched']} changed since approval, of {record['containers']} running container(s)")
    for d in record["details"]:
        if d["state"] != "verified":
            print(f"  {d['container']:14} {d['image']:32} {d['state']}")
    return 0 if record["unverified"] == 0 and record["mismatched"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
