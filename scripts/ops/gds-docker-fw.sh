#!/usr/bin/env bash
# Blocks external access to Docker-published service ports on BOTH stacks.
# Docker's DNAT rules bypass UFW, and it publishes on 0.0.0.0 AND [::], so an
# ipv4-only rule leaves every port reachable over IPv6. Both are required.
#
# THIS SCRIPT HAD NEVER BEEN RUN. It shipped in the repository with no unit, no crontab entry and no
# deploy step referencing it, so on a rebuilt host the DOCKER-USER chain stayed empty and the only thing
# keeping the stateful services private was the 127.0.0.1 bind in services_up.sh. That bind is the first
# defence; this is the second, and it was decorative. It is now installed and started by deploy.sh and
# re-applied at every boot by gds-docker-fw.service, because iptables rules do not survive a reboot and
# Docker recreates DOCKER-USER empty each time.
#
# 7474 AND 7687 WERE MISSING. Those are Neo4j's HTTP and Bolt ports, and services_up.sh publishes both. The
# old list covered the broker, the database, Qdrant, Temporal, the object store and the API but not the graph,
# so the one container with a password in an environment variable was the one left reachable if its bind ever
# changed from loopback. Found by recomputing the list from services_up.sh rather than reading it.
#
# 8000 IS ON THE LIST. The API listens on 127.0.0.1:8000 behind nginx, so nothing should ever publish it,
# and the host carried a stale `ufw allow 8000` from an earlier build. A port that must never be public is
# exactly the one worth a DROP rule: if anything ever publishes it, this is what keeps it private.
set -uo pipefail
PORTS="4222,5432,6222,6333,6334,7233,7474,7687,8000,8222,9000,9001"

add() { # binary
  local BIN="$1"
  command -v "$BIN" >/dev/null 2>&1 || return 0
  "$BIN" -C DOCKER-USER -p tcp -m multiport --dports "$PORTS" -j DROP 2>/dev/null \
    || "$BIN" -I DOCKER-USER 1 -p tcp -m multiport --dports "$PORTS" -j DROP
}

verify() { # binary
  local BIN="$1"
  command -v "$BIN" >/dev/null 2>&1 || return 0
  "$BIN" -C DOCKER-USER -p tcp -m multiport --dports "$PORTS" -j DROP >/dev/null 2>&1
}

add iptables
add ip6tables

# A rule that was not verified is not a rule. The old script discarded every error and exited 0, so a host
# with no DOCKER-USER chain (docker not up yet) looked protected. The unit fails loudly instead.
rc=0
if command -v iptables >/dev/null 2>&1 && ! verify iptables; then
  echo "gds-docker-fw: the ipv4 DROP rule is not present after applying it" >&2
  rc=1
fi
if command -v ip6tables >/dev/null 2>&1 && ! verify ip6tables; then
  echo "gds-docker-fw: the ipv6 DROP rule is not present after applying it" >&2
  rc=1
fi
exit $rc
