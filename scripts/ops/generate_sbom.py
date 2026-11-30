#!/usr/bin/env python3
"""Generate a CycloneDX SBOM for the application tree and each running image, per release."""
import json, os, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

STORE = Path("/var/lib/gds-sbom")
REPO = Path("/opt/gds-os")


def revision() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                              capture_output=True, text=True, timeout=20).stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def main() -> int:
    STORE.mkdir(parents=True, exist_ok=True)
    rev = revision()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    made = []

    def emit(label: str, cmd: list[str]) -> None:
        out = STORE / f"{stamp}-{label}.cdx.json"
        r = subprocess.run(cmd + ["--format", "cyclonedx", "--output", str(out)],
                           capture_output=True, text=True, timeout=1800)
        if r.returncode != 0 or not out.exists():
            print(f"  {label}: FAILED {r.stderr.strip()[:120]}")
            return
        try:
            components = len(json.loads(out.read_text()).get("components") or [])
        except Exception:
            components = -1
        made.append({"label": label, "file": out.name, "components": components, "revision": rev})
        print(f"  {label}: {components} component(s)")

    emit("application", ["trivy", "fs", "--quiet", "--scanners", "vuln", str(REPO / "apps/api")])
    images = subprocess.run(["docker", "ps", "--format", "{{.Image}}"], capture_output=True, text=True, timeout=60).stdout
    for image in sorted({i.strip() for i in images.splitlines() if i.strip()}):
        emit(image.replace("/", "_").replace(":", "_"), ["trivy", "image", "--quiet", image])

    manifest = STORE / "manifest.json"
    history = []
    if manifest.exists():
        try:
            history = json.loads(manifest.read_text()).get("generations") or []
        except Exception:
            history = []
    history.append({"generated_at": datetime.now(timezone.utc).isoformat(), "revision": rev, "artifacts": made})
    manifest.write_text(json.dumps({"generations": history[-50:]}, indent=2))
    print(f"manifest updated: {len(history)} generation(s), {len(made)} artifact(s) this run")
    return 0 if made else 1


if __name__ == "__main__":
    sys.exit(main())
