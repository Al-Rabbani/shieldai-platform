#!/usr/bin/env bash
# Bring up the stateful services GDS OS depends on.
#
# Reconstructed from `docker inspect` on the live host on 28 Nov 2026, because the
# previous rebuild kit lived on the old disk and was lost with it. Everything a
# rebuild needs is here so the five services come back without guessing.
#
# Healthchecks are part of the definition, not an afterthought: the compliance
# collector container_health requires each container to report healthy or be named
# in the host watchdog. The first version of this script dropped the Neo4j
# healthcheck and re-created the very failure it was written to prevent.
#
# Safe to re-run: each container is replaced, data lives on the host paths below.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
set -a; . /opt/.env; set +a

replace() { docker rm -f "$1" >/dev/null 2>&1 || true; }

# ---------------------------------------------------------------------------
# NATS — no healthcheck on purpose. The nats image is scratch-based and has no
# shell, so any in-container probe reports a healthy broker as unhealthy. It is
# named in /usr/local/bin/gds-container-watch.sh instead.
# ---------------------------------------------------------------------------
# neo4j and qdrant ship Debian packages carrying HIGH trivy findings whose fixes ARE published in
# trixie (libzstd1, zlib1g -> deb13u1). Only those packages are upgraded: a full dist-upgrade on a
# Java-based neo4j image risks pulling a new JRE under it. Built only when absent.
if ! docker image inspect gds/neo4j-patched:local >/dev/null 2>&1; then
  echo "  building gds/neo4j-patched:local"
  docker build -q -t gds/neo4j-patched:local deploy/docker/neo4j-patched >/dev/null
fi
if ! docker image inspect gds/qdrant-patched:local >/dev/null 2>&1; then
  echo "  building gds/qdrant-patched:local"
  docker build -q -t gds/qdrant-patched:local deploy/docker/qdrant-patched >/dev/null
fi

# IMAGES ARE PINNED BY DIGEST, NOT TAG. `nats:latest` is a pointer that can resolve to different content
# tomorrow, and CSF ID.RA-09 verifies a signature over the DIGEST. Measured 2 Dec 2026: two of seven running
# images carried no approval for exactly this reason - they were pulled by tag and the tag had moved since the
# last approval. A digest is the identity; update it deliberately, then re-run verify_image_signatures.py
# --approve so the approval names the new content.
# nats is DELIBERATELY left without a container healthcheck. Its image is scratch-based: there is no
# shell and no curl, only the nats-server binary, so any in-container check would have to fake it.
# Switching to nats:alpine purely to gain a shell would add an OS package layer and real CVE surface
# to a service that currently scans clean. Liveness is already measured from outside instead: the
# platform's own /health/ready includes nats, and its monitoring endpoint answers 200 on
# 127.0.0.1:8222/healthz.
replace nats
docker run -d --name nats --restart unless-stopped \
  -p 127.0.0.1:4222:4222 -p 127.0.0.1:8222:8222 \
  nats@sha256:4b83414183aa5fb87cd164962c47eaffd214e84668dc4fa4f1d4c44a3e765ee8

# ---------------------------------------------------------------------------
# Neo4j — the probe reads the credentials the container already holds rather than
# repeating them, so the healthcheck cannot drift from the login.
# ---------------------------------------------------------------------------
mkdir -p /opt/data/neo4j
replace neo4j
docker run -d --name neo4j --restart unless-stopped \
  -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 \
  -e NEO4J_AUTH="${NEO4J_USER:?NEO4J_USER missing from /opt/.env}/${NEO4J_PASSWORD:?NEO4J_PASSWORD missing from /opt/.env}" \
  -v /opt/data/neo4j:/data \
  --health-cmd 'cypher-shell -u "${NEO4J_AUTH%%/*}" -p "${NEO4J_AUTH#*/}" "RETURN 1" >/dev/null 2>&1 || exit 1' \
  --health-interval 30s --health-timeout 15s --health-retries 3 --health-start-period 90s \
  gds/neo4j-patched:local

# ---------------------------------------------------------------------------
# Qdrant
# ---------------------------------------------------------------------------
mkdir -p /opt/data/qdrant
replace qdrant
docker run -d --name qdrant --restart unless-stopped \
  -p 127.0.0.1:6333:6333 -p 127.0.0.1:6334:6334 \
  -v /opt/data/qdrant:/qdrant/storage \
  --health-cmd 'bash -c ":> /dev/tcp/127.0.0.1/6333" || exit 1' \
  --health-interval 30s --health-timeout 10s --health-retries 3 --health-start-period 30s \
  gds/qdrant-patched:local

# ---------------------------------------------------------------------------
# SeaweedFS — the S3 API the platform stores evidence in, on port 9000.
# MinIO used to sit here; its community edition was withdrawn upstream in 2026
# (Docker Hub and quay images deleted, dl.min.io returning 410, no release
# assets), so it cannot be restored. SeaweedFS speaks the same S3 API and the
# platform's client is unchanged.
#
# The probe uses nc, not wget: busybox wget in this image returns 1 against the
# S3 root even when the gateway is serving, so a wget probe would report a
# working store as broken.
# ---------------------------------------------------------------------------
mkdir -p /var/lib/seaweedfs
if [ ! -f /var/lib/seaweedfs/s3.json ]; then
  cat > /var/lib/seaweedfs/s3.json <<JSON
{"identities":[{"name":"gds","credentials":[{"accessKey":"${MINIO_ROOT_USER:?}","secretKey":"${MINIO_ROOT_PASSWORD:?}"}],"actions":["Admin","Read","Write","List","Tagging"]}]}
JSON
  chmod 600 /var/lib/seaweedfs/s3.json
fi
replace seaweedfs
docker run -d --name seaweedfs --restart unless-stopped \
  -p 127.0.0.1:9000:9000 \
  -v /var/lib/seaweedfs:/data \
  --health-cmd 'nc -z 127.0.0.1 9000 || exit 1' \
  --health-interval 30s --health-timeout 10s --health-retries 3 --health-start-period 30s \
  chrislusf/seaweedfs@sha256:7ca46aeae2f223b37e5d91593c17ab37738eec6df6ab69b48a0487f7643342b9 \
  server -dir=/data -s3 -s3.port=9000 -s3.config=/data/s3.json

# ---------------------------------------------------------------------------
# Temporal — orchestration. Two prerequisites that both fail silently:
#   * the temporal database must exist AND the role must hold CREATEDB,
#     because auto-setup creates its own schema databases on first start;
#   * BIND_ON_IP must be 0.0.0.0 or the server binds IPv6 only and
#     127.0.0.1:7233 stays closed.
# Do NOT set DYNAMIC_CONFIG_FILE_PATH: that yaml is absent from the image and
# naming it aborts startup.
# ---------------------------------------------------------------------------
sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='temporal'" | grep -q 1 \
  || sudo -u postgres createdb temporal
if [ "$(sudo -u postgres psql -tAc "SELECT rolcreatedb FROM pg_roles WHERE rolname='${POSTGRES_USER:?}'" | tr -d ' ')" != "t" ]; then
  sudo -u postgres psql -c "ALTER ROLE \"${POSTGRES_USER}\" CREATEDB" >/dev/null
fi
replace temporal
# temporalio/auto-setup:latest ships Alpine openssl 3.5.0-r0, which carries CVE-2026-31789 (fixed in
# 3.5.6-r0). Upstream :latest still ships 3.5.0-r0, so no tag bump fixes it and the OS layer is
# upgraded in a local image. Built only when absent, so a routine restart does not pay for a build.
# The Go modules inside the binary cannot be rebuilt here and are tracked as accepted risk with a
# measured reason rather than silently ignored.
if ! docker image inspect gds/temporal-patched:local >/dev/null 2>&1; then
  echo "  building gds/temporal-patched:local"
  docker build -q -t gds/temporal-patched:local deploy/docker/temporal-patched >/dev/null
fi
docker run -d --name temporal --restart unless-stopped --network host \
  -e DB=postgres12 \
  -e DB_PORT="${POSTGRES_PORT:-5432}" \
  -e DBNAME=temporal \
  -e POSTGRES_SEEDS="${POSTGRES_HOST:-127.0.0.1}" \
  -e POSTGRES_USER="${POSTGRES_USER}" \
  -e POSTGRES_PWD="${POSTGRES_PASSWORD:?}" \
  -e BIND_ON_IP=0.0.0.0 \
  --health-cmd 'temporal operator namespace list >/dev/null 2>&1 || exit 1' \
  --health-interval 30s --health-timeout 15s --health-start-period 90s --health-retries 3 \
  gds/temporal-patched:local

echo "waiting for services to answer..."
for i in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 3 http://127.0.0.1:8000/health/ready || true)
  [ "$code" = "200" ] && { echo "readiness 200"; exit 0; }
  sleep 4
done
echo "readiness did not reach 200; check: docker ps; curl -s localhost:8000/health/ready"
exit 1
