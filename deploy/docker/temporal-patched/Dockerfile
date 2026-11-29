# temporalio/auto-setup:latest ships Alpine openssl 3.5.0-r0, which carries CVE-2026-31789 (fixed in
# 3.5.6-r0). The upstream :latest image still ships 3.5.0-r0, so no tag bump fixes it and the fix has
# to be applied here. Only OS packages are upgraded: the Go binaries (stdlib, grpc, pgx, echo) are
# compiled into the image and cannot be rebuilt from this host, so those are tracked separately as
# accepted risk with a measured reason rather than silently ignored.
FROM temporalio/auto-setup:latest
USER root
RUN apk upgrade --no-cache
# restore the image's own runtime user so the container does not silently gain root
USER temporal
