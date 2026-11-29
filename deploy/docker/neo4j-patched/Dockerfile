# libzstd1 1.5.7+dfsg-1 carries a HIGH trivy finding; Debian 13 trixie publishes the fix as
# 1.5.7+dfsg-1+deb13u1. ONLY that package is upgraded: a full dist-upgrade on a Java-based image
# risks pulling a new JRE under neo4j. The user is left as the base image sets it, because neo4j's
# entrypoint must start as root to prepare /data before dropping privileges.
FROM neo4j:5-community
USER root
RUN apt-get update -qq && apt-get install -y -qq --only-upgrade libzstd1 && apt-get clean
