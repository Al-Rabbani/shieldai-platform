# libzstd1 and zlib1g carry HIGH trivy findings; Debian 13 trixie publishes fixes (deb13u1).
# ONLY those two packages are upgraded, not a full dist-upgrade.
FROM qdrant/qdrant:latest
USER root
RUN apt-get update -qq && apt-get install -y -qq --only-upgrade libzstd1 zlib1g && apt-get clean
COPY healthcheck.sh /usr/local/bin/qdrant-healthcheck.sh
RUN chmod +x /usr/local/bin/qdrant-healthcheck.sh
# Baked into the image so a rebuild keeps it: Docker otherwise runs --health-cmd under sh, and this
# image's sh has no /dev/tcp.
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
  CMD ["/usr/local/bin/qdrant-healthcheck.sh"]
