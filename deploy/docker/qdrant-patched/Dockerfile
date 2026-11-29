# libzstd1 and zlib1g carry HIGH trivy findings; Debian 13 trixie publishes fixes (deb13u1).
# ONLY those two packages are upgraded, not a full dist-upgrade.
FROM qdrant/qdrant:latest
USER root
RUN apt-get update -qq && apt-get install -y -qq --only-upgrade libzstd1 zlib1g && apt-get clean
