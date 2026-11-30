#!/bin/bash
# Prove a total host loss is survivable, from the OFF-HOST ciphertext and nothing else.
#
# WHY THIS EXISTS: the nightly dump is proven restorable, and the off-host upload logs "OFFHOST_B2 ok".
# Neither proves the thing that matters. Local restore reads a dump sitting on the same disk as the
# database, so it survives exactly the failure it is meant to cover. This drill pulls the newest
# encrypted object back OUT of Backblaze, decrypts it with the passphrase the platform already holds,
# verifies the SHA-256 recorded at dump time, restores into a scratch database and compares every
# table count against the manifest written at dump time. It touches no live table.
#
# A dump that is present but unreadable, truncated, or from a different day than its manifest is a
# FAILURE here, which is the point: presence is not restorability.
set -uo pipefail
cd /opt/gds-os || exit 1
set -a; . /opt/.env; set +a
export PYTHONPATH=/opt/gds-os/apps/api
PY=/opt/gds-os/apps/api/venv/bin/python
LOG=/var/log/gds-offhost-drill.log
REC=/var/lib/gds-offhost-drill.json
WORK=$(mktemp -d /tmp/offhost-drill.XXXXXX)
# pg_restore runs as postgres, so the work directory must be traversable by it. It holds a decrypted
# copy of every tenant's data for a few seconds, so it is group-restricted rather than world-readable.
chmod 750 "$WORK"; chgrp postgres "$WORK" 2>/dev/null || chmod 755 "$WORK"
SCRATCH=gds_offhost_verify
say() { echo "[$(date -u +%FT%TZ)] $*" | tee -a "$LOG"; }

cleanup() {
  sudo -u postgres dropdb --if-exists "$SCRATCH" >/dev/null 2>&1
  shred -u "$WORK"/*.gpg "$WORK"/*.dump 2>/dev/null
  find "$WORK" -mindepth 1 -delete 2>/dev/null
  rmdir "$WORK" 2>/dev/null
}
trap cleanup EXIT

NEWEST=$("$PY" - <<'PY'
import os, boto3
s3 = boto3.client("s3", endpoint_url=os.environ["B2_ENDPOINT"],
                  aws_access_key_id=os.environ["B2_KEY_ID"],
                  aws_secret_access_key=os.environ["B2_APPLICATION_KEY"],
                  region_name=os.environ.get("B2_REGION", "eu-central-003"))
objs = []
for page in s3.get_paginator("list_objects_v2").paginate(Bucket=os.environ["B2_BUCKET"]):
    objs.extend(page.get("Contents", []))
dumps = sorted([o for o in objs if o["Key"].endswith(".dump.gpg")],
               key=lambda o: o["LastModified"], reverse=True)
print(dumps[0]["Key"] if dumps else "")
PY
)
[ -n "$NEWEST" ] || { say "FAIL no encrypted dump found off-host"; exit 1; }
BASE=${NEWEST%.gpg}
say "drill start; newest off-host dump: $NEWEST"

"$PY" - "$NEWEST" "$BASE" "$WORK" <<'PY' || { say "FAIL download from Backblaze"; exit 1; }
import os, sys, boto3
newest, base, work = sys.argv[1], sys.argv[2], sys.argv[3]
s3 = boto3.client("s3", endpoint_url=os.environ["B2_ENDPOINT"],
                  aws_access_key_id=os.environ["B2_KEY_ID"],
                  aws_secret_access_key=os.environ["B2_APPLICATION_KEY"],
                  region_name=os.environ.get("B2_REGION", "eu-central-003"))
b = os.environ["B2_BUCKET"]
for key in (newest, base + ".sha256.gpg", base + ".counts.json.gpg"):
    s3.download_file(b, key, os.path.join(work, os.path.basename(key)))
    print("  downloaded", key)
PY

for f in "$WORK"/*.gpg; do
  out=${f%.gpg}
  gpg --batch --yes --passphrase-fd 0 --pinentry-mode loopback \
      --decrypt "$f" > "$out" 2>/dev/null <<<"$BACKUP_GPG_PASSPHRASE" \
    || { say "FAIL decrypt $(basename "$f")"; exit 1; }
done
DUMP=$(ls "$WORK"/*.dump 2>/dev/null | head -1)
SHAF=$(ls "$WORK"/*.sha256 2>/dev/null | head -1)
MAN=$(ls "$WORK"/*.counts.json 2>/dev/null | head -1)
[ -n "$DUMP" ] && [ -n "$SHAF" ] && [ -n "$MAN" ] || { say "FAIL decrypted artefacts incomplete"; exit 1; }
chown postgres:postgres "$DUMP" 2>/dev/null; chmod 600 "$DUMP"

# The .sha256 records the hash of the PLAINTEXT dump at dump time. A ciphertext that decrypts to
# something else is corruption or a wrong passphrase, and both must stop the drill.
if ( cd "$WORK" && sha256sum -c "$(basename "$SHAF")" >/dev/null 2>&1 ); then
  say "checksum verified against the hash recorded at dump time"
else
  say "FAIL checksum mismatch: the off-host copy does not match its own recorded SHA-256"; exit 1
fi

sudo -u postgres dropdb --if-exists "$SCRATCH" >/dev/null 2>&1
sudo -u postgres createdb "$SCRATCH" || { say "FAIL could not create scratch database"; exit 1; }
sudo -u postgres pg_restore -d "$SCRATCH" --no-owner --no-privileges "$DUMP" >/dev/null 2>>"$LOG" \
  || { say "FAIL pg_restore into scratch database"; exit 1; }

"$PY" - "$MAN" "$SCRATCH" "$REC" "$NEWEST" <<'PY'
import json, subprocess, sys, datetime
man_path, db, rec, key = sys.argv[1:5]
counts = json.load(open(man_path))
mismatch, checked, missing = [], 0, []
for table, expected in sorted(counts.items()):
    if expected is None or expected < 0:
        continue
    out = subprocess.run(["sudo", "-u", "postgres", "psql", "-d", db, "-tAc",
                          'select count(*) from "%s"' % table], capture_output=True, text=True)
    if out.returncode != 0:
        missing.append(table); continue
    got = int(out.stdout.strip() or 0); checked += 1
    if got != expected:
        mismatch.append({"table": table, "expected": expected, "restored": got})
ok = not mismatch and not missing
json.dump({"at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "source_object": key, "tables_in_manifest": len(counts), "tables_checked": checked,
           "mismatches": mismatch, "unreadable": missing, "ok": ok}, open(rec, "w"), indent=2)
print("  compared %d tables from the off-host manifest" % checked)
for m in mismatch[:5]:
    print("    MISMATCH %s: expected %s, restored %s" % (m["table"], m["expected"], m["restored"]))
for t in missing[:5]:
    print("    MISSING %s" % t)
print("RESULT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
PY
RC=$?
if [ $RC -eq 0 ]; then say "OFF-HOST RESTORE VERIFIED: newest ciphertext decrypts, matches its hash, and every table count matches the dump-time manifest"; else say "FAIL off-host restore did not verify (see $REC)"; fi
exit $RC
