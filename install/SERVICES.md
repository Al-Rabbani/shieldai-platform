# GDS OS — Service orchestration (AUTHORITATIVE SOURCE)

**The container definitions already exist in this repository.** They are shell scripts, not compose.
There is no compose file and none is needed.

## Where they live

| File | Purpose |
|---|---|
| `scripts/ops/services_up.sh` | **The rebuild kit.** Its own header states it was reconstructed from `docker inspect` on the live host on 28 Nov 2026, after the previous kit was lost with the old disk. This is the authoritative definition of every stateful service. |
| `scripts/ops/docker_services.sh` | The same services as individual, idempotent functions with per-service healthchecks. |

Run `bash scripts/ops/services_up.sh` on the new host. It creates volumes, builds the patched
images when absent, starts the services, then polls `/health/ready` for up to two minutes.

## The five services, as actually defined

| Service | Image | Ports (loopback only) | Data |
|---|---|---|---|
| NATS | `nats@sha256:ecf677ba…` / `4b834141…` | 4222, 8222 | none; config at `/opt/nats/nats-server.conf` |
| Neo4j | `gds/neo4j-patched:local` (built from `neo4j:5-community`) | 7474, 7687 | `/opt/data/neo4j` |
| Qdrant | `gds/qdrant-patched:local` (built from `qdrant/qdrant`) | 6333, **6334** | `/opt/data/qdrant` |
| SeaweedFS | `chrislusf/seaweedfs@sha256:7ca46aea…` | 9000 | `/var/lib/seaweedfs` |
| Temporal | `gds/temporal-patched:local` (`--network host`) | 7233 | database `temporal` in host PostgreSQL |

Images are **pinned by digest, not tag**, because a tag is a moving target and the signature
verification checks the digest.

## Corrections that matter — things I had wrong

1. **MinIO cannot be restored.** Its community edition was withdrawn upstream in 2026: Docker Hub
   and quay images deleted, `dl.min.io` returning 410, no release assets. The platform now uses
   **SeaweedFS**, which speaks the same S3 API so the client is unchanged. Any plan that starts a
   MinIO container is dead on arrival.
2. **Do NOT set `DYNAMIC_CONFIG_FILE_PATH` on Temporal.** That YAML is absent from the image and
   naming it aborts startup. An earlier draft of this bundle set it. That was wrong.
3. **Temporal must bind `BIND_ON_IP=0.0.0.0`**, or it binds IPv6 only and `127.0.0.1:7233` stays
   closed. It also runs `--network host`, so `POSTGRES_SEEDS` is `127.0.0.1`, not a docker hostname.
4. **Temporal has two silent prerequisites:** the `temporal` database must exist, and the PostgreSQL
   role must hold `CREATEDB` because auto-setup creates its own schema databases on first start.
   `services_up.sh` handles both; a hand-rolled start will not.
5. **Qdrant publishes 6334 as well as 6333** (gRPC).
6. **NATS carries no container healthcheck on purpose.** The image is scratch-based with no shell,
   so any in-container probe reports a healthy broker as down. It is watched from the host instead.

## One genuine gap remains: Redis

`REDIS_URL` defaults to `redis://localhost:6379/0` in source, and the 14 Nov readiness audit lists
Redis among seven healthy dependencies, so Redis **did** run in production. But **no container
definition for Redis exists in `scripts/ops/` or `deploy/`**. It was most likely a host package
(`redis-server`) rather than a container. Install it as a host package, or add a definition
deliberately. This is the only service without a recoverable definition.

## Status

The orchestration gap I previously called "the single biggest blocker" is **closed**. The definitions
exist, are digest-pinned, and were rebuilt from the live host. What remains unproven is only whether
they start cleanly on a fresh Ubuntu host, which is normal for any rebuild and is what the
`/health/ready` poll in `services_up.sh` exists to answer.

---

## Redis — the one unrecovered service (21 Dec 2026)

Redis is the only dependency with no definition anywhere in this repository.
`docker_services.sh` defines nats, qdrant, temporal and minio. `services_up.sh` defines
seaweedfs, temporal, qdrant, nats and neo4j. `deploy.sh` has no redis line and installs no
redis package. Yet `apps/api/gds_api/agentic/execution.py` imports `redis.asyncio`, and
`REDIS_URL` defaults to `redis://localhost:6379/0`. (`execution_engine.py`, an unawaited fork of
that file, was deleted 23 Dec 2026: its `pipe.execute()` was never awaited, so a task it enqueued
might never have been written, and three modules imported it.)

So Redis ran, was healthy, and its provisioning was never captured in the rebuild kit.

`services-redis.addendum.sh` closes it as a **reconstruction**, and says so in its own header:

| Item | Status |
|---|---|
| Host loopback, port 6379, db 0, no AUTH | **Recovered** from the code's own default |
| Consumer: agentic execution engine (context swap tier) | **Recovered** from imports |
| Image tag `redis:7-alpine` | **Reasoned.** No digest exists to recover; every other service here is digest-pinned |
| Persistence disabled (`--save "" --appendonly no`) | **Reasoned.** Correct if Redis is a cache; validate if the kernel treats it as durable |
| Health probe `redis-cli ping` | **Reasoned**, house-style, verified by PONG not by container state |

Validate before trusting: `ss -ltnp | grep 6379` must show 127.0.0.1 only, and the addendum's
own `verify_redis` must print PONG.
