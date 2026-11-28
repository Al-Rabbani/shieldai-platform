#!/usr/bin/env bash
# Bring up the stateful services GDS OS depends on.
#
# Reconstructed from `docker inspect` on the live host on 28 Nov 2026, because the
# previous rebuild kit lived on the old disk and was lost with it. Everything a
# rebuild needs is here so the five services come back without guessing.
#
# Safe to re-run: each container is replaced, data lives on the host paths below.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
set -a; . /opt/.env; set +a

replace() { docker rm -f "$1" >/dev/null 2>&1 || true; }

# ---------------------------------------------------------------------------
# NATS — no healthcheck on purpose. The nats image is scratch-based and has no
# shell, so any in-container probe reports a healthy broker as unhealthy.
# ---------------------------------------------------------------------------
replace nats
docker run -d --name nats --restart unless-stopped \
  -p 127.0.0.1:4222:4222 -p 127.0.0.1:8222:8222 \
  nats:latest

# ---------------------------------------------------------------------------
# Neo4j
# ---------------------------------------------------------------------------
mkdir -p /opt/data/neo4j
replace neo4j
docker run -d --name neo4j --restart unless-stopped \
  -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 \
  -e NEO4J_AUTH="${NEO4J_USER:?NEO4J_USER missing from /opt/.env}/${NEO4J_PASSWORD:?NEO4J_PASSWORD missing from /opt/.env}" \
  -v /opt/data/neo4j:/data \
  neo4j:5-community

# ---------------------------------------------------------------------------
# Qdrant
# ---------------------------------------------------------------------------
mkdir -p /opt/data/qdrant
replace qdrant
docker run -d --name qdrant --restart unless-stopped \
  -p 127.0.0.1:6333:6333 -p 127.0.0.1:6334:6334 \
  -v /opt/data/qdrant:/qdrant/storage \
  qdrant/qdrant:latest

# ---------------------------------------------------------------------------
# SeaweedFS — the S3 API the platform stores evidence in, on port 9000.
# MinIO used to sit here; its community edition was withdrawn upstream in 2026
# (Docker Hub and quay images deleted, dl.min.io returning 410, no release
# assets), so it cannot be restored. SeaweedFS speaks the same S3 API and the
# platform's client is unchanged.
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
  chrislusf/seaweedfs:latest \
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
docker run -d --name temporal --restart unless-stopped --network host \
  -e DB=postgres12 \
  -e DB_PORT="${POSTGRES_PORT:-5432}" \
  -e DBNAME=temporal \
  -e POSTGRES_SEEDS="${POSTGRES_HOST:-127.0.0.1}" \
  -e POSTGRES_USER="${POSTGRES_USER}" \
  -e POSTGRES_PWD="${POSTGRES_PASSWORD:?}" \
  -e BIND_ON_IP=0.0.0.0 \
  temporalio/auto-setup:latest

echo "waiting for services to answer..."
for i in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 3 http://127.0.0.1:8000/health/ready || true)
  [ "$code" = "200" ] && { echo "readiness 200"; exit 0; }
  sleep 4
done
echo "readiness did not reach 200; check: docker ps; curl -s localhost:8000/health/ready"
exit 1
