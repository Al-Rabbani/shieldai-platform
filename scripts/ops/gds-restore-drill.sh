#!/usr/bin/env bash
# Restore drill: prove the newest dump restores, by actually restoring it into a scratch database.
#
# Why this exists: until now a backup was "verified" if pg_restore could LIST its objects. Nobody had
# ever restored one, so a dump that lists cleanly but fails to load - or loads without its data -
# would have been discovered during a real incident.
#
# The comparison is against the manifest written with the dump, not live production: findings grow
# between dumps, so a live comparison would report a false failure and hide a real one.
set -uo pipefail

DEST=/var/backups/gds/daily
LOG=/var/log/gds-restore-drill.log
SCRATCH=gds_restore_drill
APP=/opt/gds-os/apps/api

log() { echo "[$(date -u +%FT%TZ)] $*" >> "$LOG"; }

alert() {
    ( cd "$APP" && set -a && . /opt/.env && set +a && PYTHONPATH=. venv/bin/python -m gds_api.backup_ops alert --reason "$1" ) >>"$LOG" 2>&1
}

NEWEST=$(ls -t "$DEST"/*.dump 2>/dev/null | head -1)
if [ -z "$NEWEST" ]; then
    log "FAIL no dump file in $DEST"
    alert "restore drill: no dump file present in $DEST"
    exit 1
fi
MANIFEST="$NEWEST.counts.json"
if [ ! -f "$MANIFEST" ]; then
    log "FAIL manifest missing for $(basename "$NEWEST")"
    alert "restore drill: no count manifest beside $(basename "$NEWEST") - cannot prove the restore"
    exit 1
fi

log "drill start dump=$(basename "$NEWEST")"
sudo -u postgres dropdb --if-exists "$SCRATCH" >>"$LOG" 2>&1
if ! sudo -u postgres createdb -T template0 "$SCRATCH" >>"$LOG" 2>&1; then
    log "FAIL cannot create scratch database"
    alert "restore drill: cannot create scratch database $SCRATCH"
    exit 1
fi

# --no-owner: the dump belongs to the app role, but the drill runs as postgres in a throwaway DB.
sudo -u postgres pg_restore -d "$SCRATCH" --no-owner --no-privileges "$NEWEST" >>"$LOG" 2>&1
RESTORE_RC=$?
[ $RESTORE_RC -ne 0 ] && log "note pg_restore exit=$RESTORE_RC (verified by row counts below)"

python3 - "$MANIFEST" "$SCRATCH" > /tmp/gds_drill_restored.json <<'PY'
import json, subprocess, sys
manifest_path, scratch = sys.argv[1], sys.argv[2]
tables = list(json.load(open(manifest_path)).keys())
counts = {}
for table in tables:
    out = subprocess.run(["sudo", "-u", "postgres", "psql", "-d", scratch, "-tAc",
                          f"select count(*) from {table}"], capture_output=True, text=True)
    counts[table] = int(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else -1
print(json.dumps(counts))
PY

( cd "$APP" && set -a && . /opt/.env && set +a && PYTHONPATH=. venv/bin/python -m gds_api.backup_ops verify \
    --manifest "$MANIFEST" --restored /tmp/gds_drill_restored.json ) >>"$LOG" 2>&1
VERDICT=$?

sudo -u postgres dropdb --if-exists "$SCRATCH" >>"$LOG" 2>&1

# Hash evidence, checked rather than assumed: the dump must still match the checksum
# written beside it at backup time.
SHA_MATCH=false
if [ -f "$NEWEST.sha256" ] && ( cd "$(dirname "$NEWEST")" && sha256sum -c "$(basename "$NEWEST").sha256" >/dev/null 2>&1 ); then
    SHA_MATCH=true
fi
if [ $VERDICT -eq 0 ] && [ "$SHA_MATCH" != "true" ]; then
    VERDICT=3
fi
if [ $VERDICT -eq 0 ]; then
    log "PASS $(basename "$NEWEST") restored with matching row counts"
else
    log "FAIL $(basename "$NEWEST") did not match its manifest"
    alert "restore drill FAILED for $(basename "$NEWEST"): restored row counts do not match the dump manifest. See /var/log/gds-restore-drill.log"
fi
# Record the outcome where the compliance collector reads it. Until now the drill
# wrote only to its log, so backup_restore_tested could never observe a drill and
# ten controls stayed unmeasured however often the drill passed.
TABLES_COMPARED=$(python3 -c "import json;print(len(json.load(open('/tmp/gds_drill_restored.json'))))" 2>/dev/null || echo 0)
if [ "$VERDICT" -eq 0 ]; then RESULT=pass; else RESULT=fail; fi
python3 - "$RESULT" "$SHA_MATCH" "$TABLES_COMPARED" "$NEWEST" <<'PYREC'
import datetime, json, os, sys
result, sha_match, tables, dump = sys.argv[1], sys.argv[2] == "true", int(sys.argv[3]), os.path.basename(sys.argv[4])
json.dump({
    "drilled_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "result": result,
    "sha256_match": sha_match,
    "table_data_entries": tables,
    "dump": dump,
    "source": "gds-restore-drill.sh",
}, open("/var/lib/gds-restore-drill.json", "w"), indent=2, sort_keys=True)
PYREC
chmod 600 /var/lib/gds-restore-drill.json
rm -f /tmp/gds_drill_restored.json
exit $VERDICT
