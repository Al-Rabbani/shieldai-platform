# GDS OS System Security Requirements

Version: 1.0
Owner: Sidique Jeleel, Global Digital Security
Effective: 2026-11-30
Review cadence: every 6 months, or whenever a component is added, removed or re-platformed

## 1. How this document is used

This document states, for every component the deployment actually installs, what its security requirements are.
The list of components is not written by hand here: the collector reads `config/supervisor/*.conf`,
`scripts/ops/services_up.sh` and `scripts/ops/deploy.sh`, and fails if a component the deployment installs has no
requirements stated below. A new component therefore cannot ship without a requirement, and a requirement cannot
outlive the component it describes.

Each requirement is written so that it can be checked by reading the deployment or the running system. Where a
requirement is not met, the control fails and names the component.

## 2. Requirement baseline

Every component, without exception, must satisfy all of the following:

- **B1 Network exposure.** It listens on the loopback interface unless it is the reverse proxy. No component binds
  `0.0.0.0` except nginx. The host firewall defaults to deny and permits only 22, 80 and 443.
- **B2 Secrets.** Credentials are read from the environment or a mode-600 file at start. No credential is compiled
  into an image, committed to the repository, or written to a log.
- **B3 No default credentials.** Any default account shipped by the vendor is either disabled or given a unique
  credential before the component is exposed to another process.
- **B4 Patching.** The component runs a supported version. A base image that upstream no longer publishes is
  replaced or patched locally and the patch is versioned in the deployment, not applied by hand.
- **B5 Supervision and restart.** It is started by supervisord, systemd or the container runtime with a restart
  policy, so it returns after a reboot without a human.
- **B6 Logging.** It logs to `/var/log/gds-os` or the journal, and log rotation is active.
- **B7 Encryption in transit.** Anything crossing the host boundary uses TLS 1.2 or later with a valid
  certificate. Intra-host traffic stays on loopback rather than being exposed to compensate for a missing link.

## 3. Component requirements

### gds-os — API service (uvicorn under supervisord)

- Binds `127.0.0.1:8000` only; nginx terminates TLS and is the only public listener.
- Every route requires authentication except health, readiness and the documented public endpoints; authorisation
  is a named permission checked against the principal's role.
- Tenant binding is established per request and cleared after it, so a pooled connection cannot inherit another
  tenant's scope.
- Cookies are `Secure`, `HttpOnly`, `SameSite=lax`; the JWT signing secret is at least 32 bytes.
- High and critical risk capability actions require an approval before execution.
- Serves the OpenAPI schema with authentication declared, so a client can tell which routes are protected.

### gds-worker — background worker

- No inbound listener of any kind. It consumes work and writes results.
- Runs as a service principal, not as root, and holds no interactive shell.
- Every task it executes is recorded with the task name, the tenant and the outcome, so a silent worker is
  detectable as a gap in the record rather than as an absence of errors.
- A failed task is retried under a bounded policy and then recorded as failed, not discarded.

### gds-kernel — policy and capability gateway

- Every capability decision is written to `capability_decisions` and every execution to `capability_executions`,
  including denials and their reason.
- The allow-list is deny-by-default: a capability not registered cannot be invoked, and an unknown capability name
  is a refusal, not a fallback.
- It never executes a mutating capability on behalf of a principal that lacks the permission, even when the caller
  is an agent acting for a human.

### postgresql — primary datastore

- Loopback only; no network exposure beyond the host.
- Row-level security is enabled and forced on every tenant table, with a null-safe predicate so an unbound session
  sees nothing rather than raising.
- The application role `gds` is not a superuser, so RLS applies to the platform's own queries.
- Backups are taken nightly, encrypted, and copied off-host; the restore is rehearsed and the rehearsal result is
  recorded.
- Audit tables are append-only in intent and are not truncated by the application.

### nginx — reverse proxy and TLS terminator

- The only component permitted to listen publicly, on 443 with an HTTP 301 redirect from 80.
- HSTS, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy` and a content security policy are set on
  every response.
- The certificate renews automatically and its remaining lifetime is measured each run; a certificate with fewer
  than 14 days remaining fails the control.
- The server block that is served is versioned in the repository. A configuration that exists only on disk is
  drift and is reported as such.

### nats — message bus

- Loopback only, with a token from the environment. No anonymous client is accepted.
- Deliberately has no container healthcheck: the image is scratch-based with no shell, so a probe reports a healthy
  broker as unhealthy. Its liveness is established by its consumers, not by a probe that cannot run.
- Message payloads carry identifiers, not credentials or bulk personal data.

### neo4j — graph store

- Loopback only; the HTTP browser interface is not exposed.
- Authentication is enabled with a unique credential from the environment; the default credential is not used.
- Data written to it is derived from the platform's own findings, not a copy of customer records.

### qdrant — vector store

- Loopback only. It ships without authentication, so loopback binding is the control that protects it and it must
  not be exposed to satisfy a convenience.
- Collections hold embeddings of the platform's own content; no raw credential or customer record is embedded.
- A rebuilt image gets a fresh scan before use, because findings keyed to an image reference lose their triage
  history when the reference changes.

### seaweedfs — S3-compatible object store

- Loopback only, with credentials from its generated `s3.json`; the bucket holding evidence is private.
- It replaces the withdrawn MinIO for evidence storage. Its readiness is probed through the S3 API, not through a
  vendor-specific health path, so a future backend swap does not leave readiness permanently red.
- Evidence objects are written with a content hash so tampering is detectable.

### temporal — workflow orchestration

- Loopback gRPC only. The frontend must answer a namespace query before the component is considered up; a
  container that starts but cannot serve is not healthy.
- Runs the locally patched image when upstream ships a vulnerable base, and the patch is versioned in
  `deploy/docker/`, not applied inside a running container.
- Its database is separate from the application schema and is created with the privileges it needs and no more.

### gds-pentest-runner — isolated pentest tool executor

- **Loopback only, on 127.0.0.1:8099**, and it is the only process on this host that holds the Docker socket. The API
  calls it over that socket and never touches Docker itself, so a flaw in the API cannot become control of the
  container runtime.
- **It holds no platform secrets.** It reads `/etc/gds/pentest-runner.env` (its own token, the image allowlist, the
  proxy image and the egress network) and never `/opt/.env`, so the process with the Docker socket has no database
  password and no API keys.
- **Every task runs in a disposable container**: read-only root filesystem, all capabilities dropped, no new
  privileges, a non-root uid, a pid limit, memory and CPU quotas, a tmpfs `/tmp`, and no mounts, devices or host
  namespaces. Those keys are not read from the request, so they cannot be smuggled in.
- **Egress is deny-by-default.** A task joins an internal Docker network with no route out; the only path is a
  per-task egress proxy that resolves once, checks every resolved address, and refuses loopback, private,
  link-local, metadata and reserved ranges whatever the allowlist says.
- **The image allowlist is the real control.** An empty allowlist refuses every task rather than defaulting to
  anything, and an image outside it is refused before a container is created.
- **A task that was not isolated is recorded as failed** even if its tool exited 0, because a run that escaped its
  isolation is not a successful run.
- **Its listener is in the authorised network map** (`network_flows`, `in-pentest-runner`), so the control that asks
  whether every listening socket is expected has an answer for it.

### prometheus — metrics collection

- Loopback scrape endpoint only. No public exposure and no remote write to a third party.
- Multi-process mode is configured so counters from multiple workers are truthful rather than resetting.
- Metrics carry no credentials, tokens or personal data in labels.

### prometheus-node-exporter — host metrics

- Loopback only. It exposes host detail that is useful to an attacker, so it is never published.
- Collectors that would expose process command lines or environment contents are not enabled.

## 4. Limitations

- **Requirements are stated per component, not per control family.** This document does not reproduce CIS
  benchmarks for each component; the CIS controls are measured separately in the compliance register.
- **Some requirements are verified by configuration, not by behaviour.** B2 and B3 are checked by reading the
  deployment and the environment, not by attempting an unauthenticated connection to every service each run.
- **No container image signing.** Images are pulled from registries and scanned after pull; provenance is not
  cryptographically verified today, and this document does not claim it is.
