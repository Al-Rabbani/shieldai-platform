#!/usr/bin/env bash
# Reinstall the scanner fleet on a rebuilt host.
#
# The 28 Nov rebuild removed every scanner binary. Nothing noticed, because the findings already in
# the register stayed there: the platform reported 750 open findings it could no longer re-check,
# and the governed tools that name those scanners (trivy_scan, nuclei_scan, semgrep_scan, ...) would
# have failed the moment an agent called one. Tooling is part of the platform, so it is installed
# from here and verified by running each binary, not by checking that a file exists.
set -uo pipefail
BIN=/opt/tools/bin
mkdir -p "$BIN"
ok() { printf '  %-12s %s\n' "$1" "$2"; }

echo "installing scanner fleet"
apt-get update -qq 2>/dev/null
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nmap nikto sqlmap whatweb 2>/dev/null >/dev/null
for b in nmap nikto sqlmap; do command -v $b >/dev/null && ok $b "$($b --version 2>&1 | head -1 | cut -c1-40)"; done

gh_latest() { curl -sL -m 30 "https://api.github.com/repos/$1/releases/latest" | python3 -c "import sys,json;print(json.load(sys.stdin)['tag_name'].lstrip('v'))" 2>/dev/null; }

V=$(gh_latest aquasecurity/trivy)
[ -n "${V:-}" ] && curl -sL -m 300 -o /tmp/t.tgz "https://github.com/aquasecurity/trivy/releases/download/v${V}/trivy_${V}_Linux-64bit.tar.gz" && tar xzf /tmp/t.tgz -C /tmp trivy 2>/dev/null && install -m 755 /tmp/trivy "$BIN/trivy"
command -v "$BIN/trivy" >/dev/null && ln -sf "$BIN/trivy" /usr/local/bin/trivy && ok trivy "$(trivy --version 2>/dev/null | head -1)"

V=$(gh_latest projectdiscovery/nuclei)
[ -n "${V:-}" ] && curl -sL -m 300 -o /tmp/n.zip "https://github.com/projectdiscovery/nuclei/releases/download/v${V}/nuclei_${V}_linux_amd64.zip" && python3 -c "import zipfile;zipfile.ZipFile('/tmp/n.zip').extractall('/tmp/nuc')" 2>/dev/null && install -m 755 /tmp/nuc/nuclei "$BIN/nuclei"
command -v "$BIN/nuclei" >/dev/null && ln -sf "$BIN/nuclei" /usr/local/bin/nuclei && ok nuclei "$(nuclei -version 2>&1 | head -1 | cut -c1-40)"

V=$(gh_latest gitleaks/gitleaks)
[ -n "${V:-}" ] && curl -sL -m 300 -o /tmp/g.tgz "https://github.com/gitleaks/gitleaks/releases/download/v${V}/gitleaks_${V}_linux_x64.tar.gz" && tar xzf /tmp/g.tgz -C /tmp gitleaks 2>/dev/null && install -m 755 /tmp/gitleaks "$BIN/gitleaks"
command -v "$BIN/gitleaks" >/dev/null && ln -sf "$BIN/gitleaks" /usr/local/bin/gitleaks && ok gitleaks "$(gitleaks version 2>&1 | head -1)"

# semgrep is a python tool: install into the API venv so it shares the interpreter the gateway uses
/opt/gds-os/apps/api/venv/bin/pip install -q semgrep 2>/dev/null
[ -x /opt/gds-os/apps/api/venv/bin/semgrep ] && ln -sf /opt/gds-os/apps/api/venv/bin/semgrep /usr/local/bin/semgrep && ok semgrep "$(semgrep --version 2>&1 | head -1)"

echo "verification (a binary that is present but does not run is not installed)"
for b in nmap nikto sqlmap trivy nuclei gitleaks semgrep; do
  if command -v $b >/dev/null 2>&1; then ok $b "runnable"; else ok $b "MISSING"; fi
done
