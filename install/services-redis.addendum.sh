#!/usr/bin/env bash
# ============================================================================
# REDIS ADDENDUM — RECONSTRUCTED, NOT RECOVERED. Read before running.
#
# WHY THIS FILE EXISTS
#   Redis is used by the platform: apps/api/gds_api/agentic/execution.py and
#   execution_engine.py both `import redis.asyncio as aioredis`, and REDIS_URL
#   defaults to redis://localhost:6379/0. The 2 Dec readiness audit lists Redis
#   as one of seven healthy dependencies.
#
#   BUT REDIS IS DEFINED NOWHERE IN THIS REPOSITORY.
#     - scripts/ops/docker_services.sh defines only: nats, qdrant, temporal, minio
#     - scripts/ops/services_up.sh defines only: seaweedfs, temporal, qdrant, nats, neo4j
#     - scripts/ops/deploy.sh contains no redis line and installs no redis package
#
#   So the original provisioning was manual or ad hoc and was NOT captured in the
#   rebuild kit. This is the only service in the stack without a recovered
#   definition, and this file is reasoned from the code's own contract, not
#   recovered from the old host.
#
# WHAT IS RECOVERED (certain)
#   REDIS_URL = redis://localhost:6379/0   -> host loopback, port 6379, db 0, no AUTH
#   Consumer  = agentic execution engine (kernel context paging / swap tier)
#
# WHAT IS REASONED (must be validated)
#   - Image tag: redis:7-alpine. NO digest was ever recorded for Redis, because no
#     definition existed to record it from. Every other service in this stack is
#     pinned by digest; this one cannot be until you pick and record one.
#   - Persistence DISABLED (--save "" --appendonly no). The code uses Redis as a
#     swap tier for context segments, so losing it on restart should be harmless.
#     VALIDATE THIS: if the kernel treats Redis as durable memory rather than a
#     cache, enable appendonly and accept the disk cost instead.
#   - No password. The code passes none, and the port is bound to 127.0.0.1 only.
# ============================================================================
set -euo pipefail

run_redis() {
  docker rm -f redis >/dev/null 2>&1 || true
  docker run -d --name redis --restart unless-stopped \
    -p 127.0.0.1:6379:6379 \
    --health-cmd 'redis-cli ping || exit 1' \
    --health-interval 30s --health-timeout 5s --health-retries 3 \
    --health-start-period 10s \
    redis:7-alpine \
    redis-server --bind 0.0.0.0 --protected-mode no --save "" --appendonly no
}

verify_redis() {
  # Proof by behaviour, not by a running container.
  local i
  for i in $(seq 1 20); do
    if docker exec redis redis-cli ping 2>/dev/null | grep -q PONG; then
      echo "redis: PONG"
      return 0
    fi
    sleep 1
  done
  echo "redis: FAILED to answer PING after 20s" >&2
  return 1
}

if [ "${BASH_SOURCE[0]}" = "${0}" ]; then
  run_redis
  verify_redis
  echo "bound to 127.0.0.1:6379 only; confirm with: ss -ltnp | grep 6379"
fi
