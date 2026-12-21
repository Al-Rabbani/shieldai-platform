#!/usr/bin/env bash
# GDS OS — residual scanner assets that scripts/ops/install_scanners.sh does NOT create.
#
# install_scanners.sh installs the binaries (nmap, nikto, sqlmap, whatweb, trivy,
# nuclei, gitleaks, semgrep) into /opt/tools/bin and verifies each by running it.
# It does NOT create the template pack, the wordlists, or the compaction helpers,
# yet the application references all three:
#   /opt/tools/nuclei-templates
#   /opt/tools/wordlists
#   /opt/tools/semgrep_compact.py
#   /opt/tools/trivy_compact.py
# This script closes only that residual gap. Run it AFTER install_scanners.sh.
# Never run before the venv exists: the semgrep copy assumes /opt/gds-os/apps/api/venv.
set -uo pipefail
REPO="${REPO:-/opt/gds-os}"
TOOLS=/opt/tools
ok(){ printf '  %-22s %s\n' "$1" "$2"; }
fail=0

mkdir -p "$TOOLS/bin" "$TOOLS/wordlists"

echo "1) nuclei template pack"
if command -v nuclei >/dev/null 2>&1 || [ -x "$TOOLS/bin/nuclei" ]; then
  NUC="$(command -v nuclei || echo "$TOOLS/bin/nuclei")"
  "$NUC" -update-templates -update-directory "$TOOLS/nuclei-templates" >/dev/null 2>&1
  n=$(find "$TOOLS/nuclei-templates" -name '*.yaml' 2>/dev/null | wc -l)
  if [ "$n" -gt 0 ]; then ok nuclei-templates "$n templates"; else ok nuclei-templates "EMPTY - check egress to the template repo"; fail=1; fi
else
  ok nuclei-templates "SKIPPED - nuclei not installed"; fail=1
fi

echo "2) wordlists"
if [ -d "$TOOLS/wordlists" ] && [ -z "$(ls -A "$TOOLS/wordlists" 2>/dev/null)" ]; then
  if command -v git >/dev/null 2>&1; then
    git clone --depth 1 https://github.com/danielmiessler/SecLists.git /tmp/seclists >/dev/null 2>&1 \
      && cp -r /tmp/seclists/Discovery/Web-Content/common.txt "$TOOLS/wordlists/" 2>/dev/null \
      && cp -r /tmp/seclists/Discovery/DNS/subdomains-top1million-5000.txt "$TOOLS/wordlists/" 2>/dev/null
    find /tmp/seclists -depth -delete 2>/dev/null
  fi
fi
w=$(ls -1 "$TOOLS/wordlists" 2>/dev/null | wc -l)
if [ "$w" -gt 0 ]; then ok wordlists "$w files"; else ok wordlists "EMPTY - supply your own wordlists"; fail=1; fi

echo "3) compaction helpers (referenced by the gateway, shipped in the repo)"
SRC="$REPO/deploy/docker/pentest-toolset"
for f in semgrep_compact.py trivy_compact.py; do
  if [ -f "$SRC/$f" ]; then
    install -m 644 "$SRC/$f" "$TOOLS/$f" && ok "$f" "installed"
  else
    ok "$f" "MISSING at $SRC"; fail=1
  fi
done

echo "4) verification — presence is not proof, so run what can be run"
[ -x "$TOOLS/bin/nuclei" ] && "$TOOLS/bin/nuclei" -version 2>&1 | head -1
[ -x "$TOOLS/bin/trivy" ]  && "$TOOLS/bin/trivy" --version 2>&1 | head -1

echo
echo "residual failures=$fail"
echo "NOTE: the semgrep rule pack lives in the pentest-toolset image at /opt/semgrep-rules."
echo "      If the gateway expects it on the host, copy it from the image, not from PyPI."
exit "$fail"
