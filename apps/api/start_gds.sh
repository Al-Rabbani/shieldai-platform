#!/bin/bash
set -a
source /opt/.env
set +a
cd /opt/gds-os/apps/api
# Production is HTTPS-only; session cookies must never travel over HTTP.
export COOKIE_SECURE=true
# PROMETHEUS_MULTIPROC_DIR lives on tmpfs, so it is empty after every boot. Without it the API
# dies on its first metric with FileNotFoundError on gauge_all_<pid>.db, crash-loops under
# supervisor, and the platform never comes back: nginx serves 502 while every container looks
# healthy. Found by the 29 Nov reboot test, where the machine booted cleanly and the API did not.
export PROMETHEUS_MULTIPROC_DIR="${PROMETHEUS_MULTIPROC_DIR:-/var/run/prometheus-multiproc}"
mkdir -p "$PROMETHEUS_MULTIPROC_DIR"
exec /opt/gds-os/apps/api/venv/bin/uvicorn gds_api.main:app --host 127.0.0.1 --port 8000 --workers 1
