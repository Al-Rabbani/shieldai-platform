#!/usr/bin/env bash
# GDS deploy: checkout -> migrate -> release stamp -> restart -> smoke -> rollback on failure.
# A deploy that cannot prove itself healthy returns to the previous commit instead of
# leaving a half-working platform. Usage: deploy.sh [ref]   (default: current branch)
set -uo pipefail
REPO=/opt/gds-os
API=http://127.0.0.1:8000
SITE=https://app.globaldigitalsecurity.io
WEB_BUNDLE=
REF="${1:-$(git -C "$REPO" rev-parse --abbrev-ref HEAD)}"
cd "$REPO" || exit 2

fail() { echo "DEPLOY FAILED: $*"; }

run_tests() {
  # A red suite must never reach production. Before this gate the only thing standing between a failing test and
  # a live host was the HTTP smoke test, and smoke cannot see a broken unit, a wrong SQL cast or a schema mismatch
  # that happens to return 200. Skip is explicit and announces itself, so a bypass is visible in the log.
  if [ "${GDS_DEPLOY_SKIP_TESTS:-0}" = "1" ]; then
    echo "  [tests] SKIPPED by GDS_DEPLOY_SKIP_TESTS=1 - this deploy is NOT test-gated"
    return 0
  fi
  echo "  [tests] checking the requirements manifest matches the installed venv"
  # The merge gate reported failure for 318 consecutive runs partly because requirements.txt had drifted
  # from what the venv actually ran (mcp 1.30.0 vs 1.23.3, PyJWT 2.15.1 vs 2.13.0), so a clean install
  # could not resolve. A manifest that no longer describes reality breaks CI, rebuild and recovery alike.
  if ! ./apps/api/venv/bin/python scripts/ops/check_requirements_drift.py >/tmp/deploy-drift.log 2>&1; then
    echo "  [tests] FAILED - requirements manifest has drifted from the installed venv"
    tail -12 /tmp/deploy-drift.log
    return 1
  fi
  echo "  [tests] $(tail -1 /tmp/deploy-drift.log)"
  echo "  [tests] running suite"
  if bash -c 'set -a; . /opt/.env 2>/dev/null; set +a; cd '"$REPO"' && PYTHONPATH='"$REPO"'/apps/api ./apps/api/venv/bin/python -m pytest tests -q' >/tmp/deploy-tests.log 2>&1; then
    echo "  [tests] $(tail -1 /tmp/deploy-tests.log)"
    return 0
  fi
  echo "  [tests] FAILED - deploy aborted, nothing was migrated or restarted"
  tail -12 /tmp/deploy-tests.log
  return 1
}


if [ -n "$(git status --porcelain)" ]; then
  fail "working tree is dirty - refusing to deploy over uncommitted changes"
  git status --porcelain | head -5
  exit 3
fi

PREV=$(git rev-parse HEAD)
PREV_BRANCH=$(git rev-parse --abbrev-ref HEAD)
echo "deploying $REF (previous $PREV on $PREV_BRANCH)"

git fetch --all --prune >/dev/null 2>&1 || echo "  note: fetch failed, using local refs"
if ! git checkout "$REF" >/dev/null 2>&1; then
  fail "cannot checkout $REF"; exit 4
fi

run_tests || { fail "test suite is red"; exit 1; }

# Security gate: secrets in the release diff, static analysis over the files this release changed, dependency CVEs,
# and a change record written to release_records. It runs BEFORE anything is installed or migrated, so a blocked
# release never touches the host. The blocking rules are ratchets against the previous release - this tree already
# carries one critical dependency advisory, and a gate that blocked on inherited debt would be switched off in a week.
echo "  [gate] running the release security gate"
if ! ./apps/api/venv/bin/python scripts/ops/release_gate.py; then
  fail "security gate blocked this release - nothing was migrated or restarted"
  exit 5
fi

echo "  installing node-exporter listen config..."
if [ -f config/prometheus/node-exporter.default ]; then
  install -m 644 config/prometheus/node-exporter.default /etc/default/prometheus-node-exporter
  systemctl restart prometheus-node-exporter 2>/dev/null || true
fi

# Nginx site config is versioned for the same reason the scrape config is: a rebuilt host must not lose
# the SSE locations, and a hand-edited server block is invisible to review. Test before reloading, and
# restore the previous file if the test fails, so a bad config can never take the site down.
# Supervisor program definitions (gds-os, gds-worker, gds-kernel) carry settings two earlier fixes depend on:
# GDS_DB_POOL_ENABLED for the API's pooled connections, and PROMETHEUS_MULTIPROC_DIR for multiprocess metrics.
# They existed ONLY at /etc/supervisor/conf.d, so a rebuild would have silently reverted both to their defaults.
if [ -d config/supervisor ]; then
  supervisor_changed=0
  for f in config/supervisor/*.conf; do
    [ -f "$f" ] || continue
    target="/etc/supervisor/conf.d/$(basename "$f")"
    if ! cmp -s "$f" "$target"; then
      echo "  installing supervisor config $(basename "$f")"
      [ -f "$target" ] && cp "$target" "$target.bak.$(date +%s)"
      install -m 644 "$f" "$target"
      supervisor_changed=1
    fi
  done
  if [ "$supervisor_changed" = "1" ]; then
    supervisorctl reread >/dev/null 2>&1 || true
    supervisorctl update >/dev/null 2>&1 || true
    echo "    supervisor reread and updated"
  fi
fi

# Install every nginx site file the repository carries. This used to name gds-os alone, and gds-api - the file that
# actually serves api.globaldigitalsecurity.io, because nginx serves the FIRST matching server block and gds-api loads
# before gds-os - existed only on disk. A config that is not versioned cannot be reviewed, diffed or rebuilt.
# The disclosure page that /.well-known/security.txt points at. Installed from the release so the published policy
# cannot drift from the document behind it.
if [ -d config/disclosure ]; then
  install -d -m 755 /var/www/disclosure
  for f in config/disclosure/*; do
    install -m 644 -o root -g root "$f" "/var/www/disclosure/$(basename "$f")"
  done
  echo "  installed disclosure pages"
fi

if [ -d config/nginx ]; then
  nginx_changed=0
  for f in config/nginx/*; do
    [ -f "$f" ] || continue
    name="$(basename "$f")"
    target="/etc/nginx/sites-available/$name"
    if ! cmp -s "$f" "$target"; then
      echo "  installing nginx site config $name"
      [ -f "$target" ] && cp "$target" "$target.bak.$(date +%s)"
      install -m 644 "$f" "$target"
      nginx_changed=1
    fi
    [ -L "/etc/nginx/sites-enabled/$name" ] || ln -sf "$target" "/etc/nginx/sites-enabled/$name"
  done
  if [ "$nginx_changed" = "1" ]; then
    if nginx -t >/dev/null 2>&1; then
      systemctl reload nginx && echo "    nginx reloaded"
    else
      echo "    ERROR: nginx -t failed; restoring the previous configs"
      for f in config/nginx/*; do
        name="$(basename "$f")"
        [ -f "/etc/nginx/sites-available/$name.bak."* ] 2>/dev/null || continue
        cp "$(ls -t /etc/nginx/sites-available/$name.bak.* 2>/dev/null | head -1)" "/etc/nginx/sites-available/$name"
      done
      nginx -t >/dev/null 2>&1 && systemctl reload nginx
      echo "    reverted"
      exit 1
    fi
  fi
fi
echo "  installing cron and prometheus configuration..."
# Scheduled jobs were hand-typed on the host, so a rebuild silently lost paging and webhook delivery.
# The log directory must exist and be postgres-writable: /var/log itself is not, which is why both jobs ran
# for days with no output anywhere and nobody could prove they had ever executed.
#
# NOTE: this used to be nested INSIDE the prometheus check below, so a missing scrape file silently
# skipped installing the entire crontab - every backup, scan, reaper and paging job with it.
if [ -f config/cron/root.crontab ]; then
  # The root crontab carries patching, backups, scans, reapers and the paging watchers. It used to exist only on
  # the host, so a rebuild lost every job and a hand edit was invisible to review.
  if ! crontab -l 2>/dev/null | cmp -s - config/cron/root.crontab; then
    echo "  installing root crontab from config/cron/root.crontab"
    crontab config/cron/root.crontab
  fi
fi
install -d -o postgres -g postgres -m 0755 /var/log/gds
for f in config/cron/*; do
  [ -f "$f" ] || continue
  install -m 644 "$f" "/etc/cron.d/$(basename "$f")"
  # only create when absent: install from /dev/null TRUNCATES, which wiped the cron evidence on every deploy
  [ -f "/var/log/gds/$(basename "$f").log" ] || install -o postgres -g postgres -m 0644 /dev/null "/var/log/gds/$(basename "$f").log"
done
# Prometheus here is 2.31.2, which predates scrape_config_files (2.43+), so every scrape job must live
# in prometheus.yml itself. The old layout installed a separate gds.yml that NOTHING referenced, so
# gds-api and gds-worker were never scraped while the platform exported 107 metrics no collector asked for.
if [ -f config/prometheus/prometheus.default ]; then
  install -m 644 config/prometheus/prometheus.default /etc/default/prometheus
fi
# The rules directory must exist and be populated BEFORE promtool validates prometheus.yml: a rule_files glob that
# matches nothing fails the check, and the old code would then leave the previous config in place while reporting a
# reload. These files used to live only on the host, so a rebuild came back with zero alert rules.
if [ -d config/prometheus/rules ]; then
  install -d -m 0755 /etc/prometheus/rules
  for f in config/prometheus/rules/*.yml; do
    [ -f "$f" ] || continue
    install -m 644 "$f" "/etc/prometheus/rules/$(basename "$f")"
    chown prometheus:prometheus "/etc/prometheus/rules/$(basename "$f")"
  done
  echo "  prometheus rules installed"
fi
if [ -f config/prometheus/prometheus.yml ]; then
  install -m 644 config/prometheus/prometheus.yml /etc/prometheus/prometheus.yml
  chown prometheus:prometheus /etc/prometheus/prometheus.yml
  if promtool check config /etc/prometheus/prometheus.yml >/dev/null 2>&1; then
    systemctl is-active --quiet prometheus && systemctl reload prometheus || true
    echo "  prometheus config installed and reloaded"
  else
    echo "  WARNING: prometheus config failed promtool validation; NOT reloading"
  fi
else
  echo "  WARNING: config/prometheus/prometheus.yml missing, leaving the scrape config untouched"
fi

echo "  installing web assets..."
if [ -f web/gds_app.html ]; then
  echo "  building the client..."
  if ! apps/api/venv/bin/python scripts/ops/build_client.py; then
    # fail() only prints (no set -e), so without this exit the deploy carried on and installed whatever was
    # already in web/dist, then migrated, restarted and printed DEPLOY OK.
    fail "client build failed - aborting before anything is installed"
    exit 8
  fi
  # Install the built artifact, never the source, and prove the bytes served are the bytes recorded.
  install -m 644 web/dist/gds_app.html /var/www/gds_app.html
  SERVED_SHA=$(sha256sum /var/www/gds_app.html | cut -d' ' -f1)
  MANIFEST_SHA=$(python3 -c "import json;print(json.load(open('web/dist/manifest.json'))['sha256'])")
  if [ "$SERVED_SHA" != "$MANIFEST_SHA" ]; then
    fail "served client does not match its build manifest - aborting"
    exit 9
  fi
  echo "    client installed and verified ($(echo $SERVED_SHA | cut -c1-16))"
else
  echo "  WARNING: web/gds_app.html missing, leaving the served file untouched"
fi
# ---- Boot unlock and log retention -----------------------------------------------------------------
# Both of these live on the host rather than in the repo's runtime paths, and both were lost in the
# 27 Nov rebuild, each silently taking compliance controls with it: without the init-premount script
# the initramfs comes up with no address and the disk can only be unlocked from the hosting console,
# and without the logrotate file the log_retention collector has nothing to read.
install -d -m 0755 /etc/initramfs-tools/scripts/init-premount
install -m 755 deploy/initramfs/00-gds-net /etc/initramfs-tools/scripts/init-premount/00-gds-net
install -m 644 deploy/logrotate/gds-os /etc/logrotate.d/gds-os
# Rebuild the initramfs only when the image is actually missing the script. Rebuilding on every
# deploy is slow and rewrites the image the boot chain depends on for no reason.
if command -v lsinitramfs >/dev/null 2>&1 && ! lsinitramfs "/boot/initrd.img-$(uname -r)" 2>/dev/null | grep -q '00-gds-net'; then
  echo "  rebuilding initramfs to include the unlock network script"
  update-initramfs -u -k all || echo "  WARNING: update-initramfs failed, unlock network script is not in the image"
fi

# ---- PostgreSQL WAL archiving --------------------------------------------------------------------
# Lost in the 28 Nov rebuild: the cluster came back with a vanilla config, archive_mode was off and
# not one WAL segment had ever been archived, so there was no recovery point between nightly dumps.
# measure_platform.py reports archive_mode, which is how the regression surfaced.
PGVER=$(ls /etc/postgresql 2>/dev/null | head -1)
if [ -n "$PGVER" ] && [ -d "/etc/postgresql/$PGVER/main" ]; then
  install -d -o postgres -g postgres -m 0700 /var/lib/postgresql/wal_archive
  install -d -o postgres -g postgres -m 0700 /var/backups/pitr
  if [ -f deploy/postgres/10-gds-archive.conf ]; then
    if ! cmp -s deploy/postgres/10-gds-archive.conf "/etc/postgresql/$PGVER/main/conf.d/10-gds-archive.conf"; then
      install -m 644 deploy/postgres/10-gds-archive.conf "/etc/postgresql/$PGVER/main/conf.d/10-gds-archive.conf"
      echo "  installing PostgreSQL WAL archive config"
    fi
    # archive_mode only takes effect on a restart, so restart ONLY when it is actually off rather
    # than bouncing the database on every deploy.
    if [ "$(sudo -u postgres psql -tAc 'show archive_mode' 2>/dev/null | tr -d ' ')" != "on" ]; then
      systemctl restart postgresql && echo "  restarted PostgreSQL to enable archive_mode"
    fi
  fi
fi

# ---- tmpfiles: metrics scratch directory -----------------------------------------------------------
# /run is tmpfs, so PROMETHEUS_MULTIPROC_DIR vanishes on reboot and the API dies on its first
# metric. Installed here so a rebuild restores it.
install -m 644 deploy/tmpfiles/gds-prometheus.conf /etc/tmpfiles.d/gds-prometheus.conf
systemd-tmpfiles --create /etc/tmpfiles.d/gds-prometheus.conf 2>/dev/null || true

# ---- Scanner fleet -------------------------------------------------------------------------------
# The 28 Nov rebuild removed every scanner binary and NOTHING noticed, because the findings those
# scanners had already produced stayed in the register: the platform reported 750 findings it could
# no longer re-check, and every governed scanner tool would have failed the moment an agent called
# one. Tooling is part of the platform. Install only when something is genuinely missing.
if ! command -v trivy >/dev/null 2>&1 || ! command -v nuclei >/dev/null 2>&1 || ! command -v semgrep >/dev/null 2>&1; then
  echo "  scanner fleet incomplete, installing"
  bash scripts/ops/install_scanners.sh 2>&1 | tail -6
fi

# ---- React app (apps/web) ------------------------------------------------------------------------------
# Step 8. The app lives in the repo so this stage can see a frontend change. It is deliberately placed before
# migrations and before the API restart: a broken frontend must not be able to take the platform down with it.
echo "  building the React app (apps/web)..."
WEB="$REPO/apps/web"
if [ ! -f "$WEB/package.json" ]; then
  echo "    WARNING: apps/web/package.json missing, leaving /var/www/app-v2 untouched"
else
  # The product surface is built here, so the toolchain is a deploy prerequisite, not an assumption.
  # scripts/ops/build_client.py used to state "this host has no node", which contradicted this stage;
  # when it was written nothing built the React app on the host. Naming the requirement here means a
  # host without node fails with the reason instead of an unexplained exit 10 from npm ci.
  if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    fail "node and npm are required to build the product surface (apps/web) and are not on PATH"
    exit 16
  fi
  echo "    toolchain: node $(node --version), npm $(npm --version)"

  if [ ! -d "$WEB/node_modules" ] || [ "$WEB/package-lock.json" -nt "$WEB/node_modules/.package-lock.json" ]; then
    echo "    installing web dependencies (lockfile newer than node_modules)"
    if ! ( cd "$WEB" && npm ci --no-audit --no-fund >/tmp/deploy-web-npm.log 2>&1 ); then
      tail -12 /tmp/deploy-web-npm.log
      fail "web dependency install failed"
      exit 10
    fi
  fi

  # The adapter is the one file every page reads its data through, so its tests are the cheapest possible
  # regression net: a wrong path, an invented row or a lost server message all fail here in about a second.
  if ! ( cd "$WEB" && node --test tests/ >/tmp/deploy-web-tests.log 2>&1 ); then
    echo "    adapter tests FAILED:"
    grep -E "^not ok|^# fail" /tmp/deploy-web-tests.log | head -10
    fail "web adapter tests failed - the live frontend was not touched"
    exit 11
  fi
  echo "    adapter tests: $(grep -E '^# pass' /tmp/deploy-web-tests.log | head -1 | tr -s ' ')"

  # Lint before build, because vite does not check that a component exists. On 21 Dec a page rendered
  # <BoardReportDetail /> without importing it: the build succeeded, the bundle shipped, and the panel would
  # have thrown ReferenceError the first time a reader expanded it. `npm run lint` carries
  # react/jsx-no-undef for exactly that, and it was off until this gate was added.
  if ! ( cd "$WEB" && npm run lint >/tmp/deploy-web-lint.log 2>&1 ); then
    tail -12 /tmp/deploy-web-lint.log
    fail "web lint failed - the live frontend was not touched"
    exit 17
  fi

  if ! ( cd "$WEB" && npm run build >/tmp/deploy-web-build.log 2>&1 ); then
    tail -12 /tmp/deploy-web-build.log
    fail "web build failed - the live frontend was not touched"
    exit 12
  fi

  # A build that emits no index.html, or one with no mount point, is a blank page in production - and a blank
  # page is what this frontend did for a whole session before anyone measured it.
  if [ ! -s "$WEB/dist/index.html" ] || ! grep -q 'id="root"' "$WEB/dist/index.html"; then
    fail "web build produced no mountable index.html"
    exit 13
  fi
  WEB_BUNDLE=$(grep -oE '/v2/assets/index-[A-Za-z0-9_-]+\.js' "$WEB/dist/index.html" | head -1)
  if [ -z "$WEB_BUNDLE" ]; then
    fail "built index.html references no /v2/ bundle - the vite base is wrong"
    exit 14
  fi
  # The /v2/ prefix is the URL base, not a directory: the bundle lives at dist/assets/, so strip the base
  # before looking for it on disk. Without this the check failed on a perfectly good build.
  if [ ! -s "$WEB/dist${WEB_BUNDLE#/v2}" ]; then
    fail "index.html references $WEB_BUNDLE but the build did not emit it"
    exit 15
  fi

  # Keep the previous bundle. A frontend rollback should not require a rebuild of a commit that no longer exists.
  rm -rf /var/www/app-v2.prev
  if [ -d /var/www/app-v2 ]; then cp -a /var/www/app-v2 /var/www/app-v2.prev; fi
  rsync -a --delete "$WEB/dist/" /var/www/app-v2/
  chown -R www-data:www-data /var/www/app-v2

  # Prove the bytes served are the bytes built, the same discipline the legacy client uses.
  SERVED_WEB=$(sha256sum /var/www/app-v2/index.html | cut -d' ' -f1)
  BUILT_WEB=$(sha256sum "$WEB/dist/index.html" | cut -d' ' -f1)
  if [ "$SERVED_WEB" != "$BUILT_WEB" ]; then
    fail "served frontend does not match the build"
    exit 16
  fi
  printf '{"commit":"%s","bundle":"%s","built_at":"%s"}\n' "$(git rev-parse HEAD)" "$WEB_BUNDLE" \
    "$(date -u +%FT%TZ)" > /var/www/app-v2/build-manifest.json
  echo "    installed $WEB_BUNDLE ($(echo $SERVED_WEB | cut -c1-16))"
fi

NEW=$(git rev-parse HEAD)
echo "  target commit: $NEW"

stamp_release() {
  printf '{"sha":"%s","branch":"%s","deployed_at":"%s"}\n' "$1" "$(git rev-parse --abbrev-ref HEAD)" "$(date -u +%FT%TZ)" > "$REPO/RELEASE"
}

echo "  applying migrations..."
if ! apps/api/venv/bin/python scripts/ops/migrate.py; then
  fail "migration failed, rolling back"
  git checkout "$PREV" >/dev/null 2>&1; stamp_release "$PREV"
  supervisorctl restart gds-os gds-worker gds-kernel >/dev/null 2>&1
  exit 5
fi
stamp_release "$NEW"

# ---- Pentest isolation runner (M2) ------------------------------------------------------------
# The runner holds the Docker socket so the API never does. Its code, its egress proxy image and its
# unit are all versioned here: without this stage a fix to the runner would be committed and
# deployed while the host kept running the old copy, which is exactly the failure this prevents.
echo "  installing the pentest isolation runner..."
install -d -m 755 /opt/gds-runner
install -m 644 -o root -g root apps/pentest_runner/runner.py /opt/gds-runner/runner.py
if [ ! -x /opt/gds-runner/venv/bin/python ]; then
  python3 -m venv /opt/gds-runner/venv
  /opt/gds-runner/venv/bin/pip install -q --upgrade pip
  /opt/gds-runner/venv/bin/pip install -q "docker==7.1.0"
fi
id gds-runner >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin gds-runner
usermod -aG docker gds-runner >/dev/null 2>&1 || true
if ! docker build -q -t gds/egress-proxy:local -f deploy/docker/egress-proxy/Dockerfile deploy/docker/egress-proxy >/dev/null; then
  fail "the egress proxy image could not be built"
fi
install -m 644 -o root -g root deploy/systemd/gds-pentest-runner.service /etc/systemd/system/gds-pentest-runner.service
# The Docker port firewall: installed, enabled and STARTED here, and re-applied at every boot by its unit.
# It shipped for months with nothing referencing it, so it had never run on any host. Docker's DNAT rules
# bypass UFW, so without this the 127.0.0.1 binds in services_up.sh are the only thing keeping the stateful
# services private. A firewall that is installed but not enabled is the same as no firewall.
install -m 755 -o root -g root scripts/ops/gds-docker-fw.sh /usr/local/bin/gds-docker-fw.sh
install -m 644 -o root -g root deploy/systemd/gds-docker-fw.service /etc/systemd/system/gds-docker-fw.service
systemctl daemon-reload >/dev/null 2>&1 || true
systemctl enable --quiet gds-docker-fw.service >/dev/null 2>&1 || true
if ! systemctl restart gds-docker-fw.service >/dev/null 2>&1; then
  fail "the Docker port firewall could not be started (systemctl status gds-docker-fw)"
fi
# The toolset image is built from the host's own verified scanner binaries, and nuclei needs its
# templates beside them. Without this stage a rebuild would leave the loop unable to start a task,
# because the runner's allowlist names an image nobody built.
if [ -d /opt/tools/bin ] && [ -x /opt/tools/bin/nuclei ]; then
  if [ ! -d /opt/tools/nuclei-templates ]; then
    [ -d /root/nuclei-templates ] && mv /root/nuclei-templates /opt/tools/nuclei-templates
  fi
  if [ ! -d /opt/tools/nuclei-templates ]; then
    echo "    fetching nuclei templates (first run)..."
    nuclei -update-templates -silent >/dev/null 2>&1 || true
    [ -d /root/nuclei-templates ] && mv /root/nuclei-templates /opt/tools/nuclei-templates
  fi
  if [ -d /opt/tools/nuclei-templates ]; then
    install -m 644 -o root -g root deploy/docker/pentest-toolset/semgrep_compact.py /opt/tools/semgrep_compact.py
    install -m 644 -o root -g root deploy/docker/pentest-toolset/trivy_compact.py /opt/tools/trivy_compact.py
    if ! docker build -q -t gds/pentest-toolset:local -f deploy/docker/pentest-toolset/Dockerfile /opt/tools >/dev/null; then
      fail "the pentest toolset image could not be built"
    fi
  else
    echo "    toolset image skipped: no nuclei templates available"
  fi
else
  echo "    toolset image skipped: the scanner fleet is not installed"
fi

if [ -f /etc/gds/pentest-runner.env ]; then
  systemctl daemon-reload
  systemctl enable gds-pentest-runner >/dev/null 2>&1 || true
  systemctl restart gds-pentest-runner || fail "the pentest isolation runner did not start"
else
  echo "    runner not started: /etc/gds/pentest-runner.env is absent, so it has no token"
fi

# Install the ops scripts that now live in version control. Without this the host copy in
# /usr/local/bin silently keeps running an older backup/watcher/drill than the repo holds - the
# failure mode where a fix is committed, reviewed and deployed, and the scheduled job never sees it.
echo "  installing ops scripts..."
for script in gds-backup.sh gds-backup-watch.sh gds-restore-drill.sh gds-offhost-restore-drill.sh gds-pitr-rehearsal.sh gds-wal-prune.sh gds-service-watch.sh gds-temporal-probe.py gds-b2-upload.py run_cloud_scan.py assess_compliance.py build_risk_register.py gds-os-update.sh onboard_tenant.py gds-page.py gds-raise-alert.py gds-webhook-dispatch.py enforce_retention.py ci_status.py test_isolation.py audit_impact.py derive_corrective_actions.py ai_risk_cycle.py correlate_findings.py verify_image_signatures.py lifecycle_register.py network_map.py; do
  if [ -f "scripts/ops/$script" ]; then
    install -m 750 -o root -g root "scripts/ops/$script" "/usr/local/bin/$script" \
      && echo "    installed $script" || fail "could not install $script"
  fi
done

# The pager runs as postgres because it must see every tenant's notifications, and /opt/.env is
# 0600 root:postgres, so it could not read one delivery credential and reported "no delivery channel
# configured" on every five-minute run. It gets its own file with only the channel variables rather
# than widening the permissions of the whole secret set.
if [ -r /opt/.env ]; then
  ( grep -E '^(SLACK_WEBHOOK_URL|RESEND_API_KEY|RESEND_FROM)=' /opt/.env || true ) > /opt/gds-pager.env
  chown root:postgres /opt/gds-pager.env
  chmod 640 /opt/gds-pager.env
  echo "    wrote /opt/gds-pager.env ($(wc -l < /opt/gds-pager.env) delivery variables)"
fi

# Two of these scripts run from cron as postgres (config/cron/gds-paging and gds-webhooks), and the loop
# above installs root:root 0750. That is correct for every root-run script and fatal for these two: postgres
# cannot execute a root:root 0750 file, so the pager and the webhook dispatcher stop running entirely. Caught
# on the host immediately after they were added to the loop - the pager failed with Permission denied.
install -m 750 -o root -g postgres "scripts/ops/gds-page.py" "/usr/local/bin/gds-page.py" \
  && echo "    installed gds-page.py (group postgres, runs as postgres)" || fail "could not install gds-page.py"
install -m 750 -o root -g postgres "scripts/ops/gds-webhook-dispatch.py" "/usr/local/bin/gds-webhook-dispatch.py" \
  && echo "    installed gds-webhook-dispatch.py (group postgres, runs as postgres)" || fail "could not install gds-webhook-dispatch.py"
install -m 750 -o root -g postgres "scripts/ops/gds-raise-alert.py" "/usr/local/bin/gds-raise-alert.py" \
  && echo "    installed gds-raise-alert.py (group postgres, runs as postgres)" || fail "could not install gds-raise-alert.py"

echo "  restarting services..."
supervisorctl restart gds-os gds-worker gds-kernel >/dev/null 2>&1

smoke() {
  local i
  for i in $(seq 1 15); do
    sleep 2
    local h r
    h=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' "$API/health" 2>/dev/null)
    r=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' "$API/health/ready" 2>/dev/null)
    [ "$h" = "200" ] && [ "$r" = "200" ] && break
    [ "$i" = "15" ] && { echo "  health never reached 200 (h=$h r=$r)"; return 1; }
  done
  local sha
  sha=$(curl -sS -m 5 "$API/health/version" 2>/dev/null | sed -n 's/.*"sha": *"\([0-9a-f]*\)".*/\1/p')
  if [ -n "$sha" ] && [ "$sha" != "$NEW" ]; then
    echo "  runtime reports $sha but expected $NEW"; return 1
  fi
  local count
  count=$(sudo -u postgres psql -d gds_os -tAc "SELECT count(*) FROM security_findings;" 2>/dev/null | tr -d ' ')
  if [ -z "$count" ] || [ "$count" -lt 1 ]; then
    echo "  findings read returned '$count' - data layer unreachable"; return 1
  fi
  # The frontend is part of the product, so a deploy that left an older bundle being served is not a success.
  local served_bundle
  served_bundle=$(curl -sS -m 5 "$SITE/v2/" 2>/dev/null | grep -oE '/v2/assets/index-[A-Za-z0-9_-]+\.js' | head -1)
  if [ -n "$WEB_BUNDLE" ] && [ "$served_bundle" != "$WEB_BUNDLE" ]; then
    echo "  /v2/ serves '${served_bundle:-nothing}' but this deploy built '$WEB_BUNDLE'"; return 1
  fi
  echo "  smoke ok: health 200, version $sha, findings $count, frontend $served_bundle"
  return 0
}

if [ "${GDS_DEPLOY_FORCE_FAIL:-0}" = "1" ]; then
  echo "  [self-test] forcing smoke failure to exercise rollback"
else
  if smoke; then
    # Only now is the change a release: the gate's verdict is not a deploy, so the record is marked promoted after
    # smoke passes, and the collector compares that record against the sha the running API reports.
    ./apps/api/venv/bin/python scripts/ops/release_gate.py --promote \
      || echo "  note: the release record could not be marked promoted"
    echo "DEPLOY OK: $NEW"; exit 0
  fi
fi

echo "  rolling back to $PREV"
# Restore the BRANCH, not the bare sha. Rolling back to a commit leaves the repo
# detached, so a later commit would be orphaned off the tip.
git checkout "$PREV_BRANCH" >/dev/null 2>&1 || git checkout "$PREV" >/dev/null 2>&1
stamp_release "$PREV"
supervisorctl restart gds-os gds-worker gds-kernel >/dev/null 2>&1
sleep 5
if GDS_DEPLOY_FORCE_FAIL=0 smoke >/dev/null 2>&1; then
  fail "rollback complete, platform restored to $PREV"
  exit 6
else
  fail "ROLLBACK VERIFICATION FAILED - manual intervention required"
  exit 7
fi
