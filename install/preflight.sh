#!/usr/bin/env bash
# GDS OS install preflight. Read-only checks. Exits non-zero if a hard requirement fails.
# Not executed on a clean Ubuntu host yet; syntax-checked only.
set -uo pipefail
fail=0; warn=0
ok(){ printf '  OK    %s\n' "$1"; }
bad(){ printf '  FAIL  %s\n' "$1"; fail=$((fail+1)); }
wrn(){ printf '  WARN  %s\n' "$1"; warn=$((warn+1)); }

echo "GDS OS preflight"
echo "-- OS --"
if [ -r /etc/os-release ]; then . /etc/os-release; echo "  info  ${PRETTY_NAME:-unknown}"; fi
case "${ID:-}:${VERSION_ID:-}" in
  ubuntu:22.04|ubuntu:24.04) ok "supported Ubuntu release" ;;
  *) wrn "expected Ubuntu 22.04 or 24.04" ;;
esac

echo "-- prerequisites --"
command -v python3.11 >/dev/null && ok "python3.11" || bad "python3.11 missing"
python3.11 -c 'import venv' 2>/dev/null && ok "python3.11 venv module" || bad "python3.11 venv module missing"
command -v psql >/dev/null && ok "psql client" || bad "psql client missing"
if command -v psql >/dev/null; then
  v=$(psql --version 2>/dev/null | grep -oE '[0-9]+' | head -1)
  [ "${v:-0}" -ge 15 ] && ok "PostgreSQL client >= 15" || wrn "PostgreSQL client is ${v:-unknown}, expected 15"
fi
for c in nginx supervisorctl redis-cli docker git; do
  command -v "$c" >/dev/null && ok "$c" || wrn "$c missing"
done

echo "-- filesystem layout --"
[ -d /opt ] && [ -w /opt ] && ok "/opt exists and is writable" || bad "/opt missing or not writable"
[ -d /opt/gds-os ] && ok "/opt/gds-os present" || wrn "/opt/gds-os absent (expected before source copy)"
[ -f /opt/.env ] && ok "/opt/.env present" || wrn "/opt/.env absent (create from install/.env.example)"
if [ -f /opt/.env ]; then
  m=$(stat -c '%a' /opt/.env 2>/dev/null)
  [ "$m" = "600" ] && ok "/opt/.env is 0600" || bad "/opt/.env mode is $m, must be 600"
fi
[ -d /opt/tools/bin ] && ok "/opt/tools/bin present" || wrn "/opt/tools/bin absent (scanner binaries not in repo)"
[ -d /opt/gds-runner ] && ok "/opt/gds-runner present" || wrn "/opt/gds-runner absent (runner not in repo)"

echo "-- capacity --"
avail=$(df -Pk /opt 2>/dev/null | awk 'NR==2{print $4}')
[ "${avail:-0}" -ge 5242880 ] && ok ">=5GB free on /opt" || wrn "less than 5GB free on /opt"

echo "-- ports --"
for p in 5432 8000 80 443; do
  if command -v ss >/dev/null && ss -ltn 2>/dev/null | grep -q ":$p "; then wrn "port $p already in use"; else ok "port $p free"; fi
done

echo
echo "result: failures=$fail warnings=$warn"
[ "$fail" -eq 0 ] || exit 1
