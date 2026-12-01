# The egress proxy image. Baked rather than bind-mounted so the proxy container needs no host path
# at all, and so the code that enforces the allowlist is versioned in the repo rather than sitting
# at whatever path happens to be on the host.
FROM python:3.12-alpine

# Stdlib only: the proxy imports nothing outside the standard library, so there is no package to
# resolve at build time and nothing to audit beyond the interpreter.
COPY egress_proxy.py /proxy/egress_proxy.py

# Non-root, and the proxy never needs to write anywhere: it listens and forwards.
RUN adduser -D -H -u 10001 proxy
USER 10001:10001

EXPOSE 8100
ENTRYPOINT ["python3", "/proxy/egress_proxy.py"]
