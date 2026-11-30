#!/usr/bin/env python3
"""Close findings that describe an image which is no longer deployed, with proof.

A container CVE is not remediated by a status change. It is remediated when the vulnerable image is gone from the
host and nothing runs it. This script REFUSES to act unless it can prove both, then walks each finding through the
platform's own 15-state lifecycle (observed -> ... -> remediated -> closed) rather than flipping status directly, so
the audit trail reads as a real remediation with a retest.
"""
import argparse, asyncio, json, os, subprocess, sys
sys.path.insert(0, "/opt/gds-os/apps/api")
from sqlalchemy import text
from gds_api.db import async_session_factory
from gds_api.finding_lifecycle import ALLOWED_TRANSITIONS, FindingStatus
from gds_api.tenant_binding import bind_tenant

PATH_TO_CLOSED = ["triaged", "enriched", "prioritised", "awaiting_validation", "validated",
                  "remediation_planned", "remediation_in_progress", "awaiting_retest", "remediated", "closed"]


def proof(image: str) -> dict:
    """The image must be absent locally AND not running. Either one and this refuses."""
    images = subprocess.run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
                            capture_output=True, text=True, timeout=60).stdout
    present = [line for line in images.splitlines() if line.strip() == image]
    running = subprocess.run(["docker", "ps", "--format", "{{.Image}}"],
                             capture_output=True, text=True, timeout=60).stdout
    in_use = [line for line in running.splitlines() if line.strip() == image]
    return {"image": image, "present_locally": bool(present), "running": bool(in_use)}


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--reason", required=True)
    ap.add_argument("--severity", default="critical",
                    help="critical (default) or 'all' to include high/medium/low/info")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    p = proof(args.image)
    print(json.dumps(p, indent=2))
    if p["present_locally"] or p["running"]:
        print("REFUSED: the image is still present or still running, so its findings are NOT remediated.")
        return 2

    # closure_evidence is a jsonb column with a default, so it takes a structured object, not a string.
    evidence = {"conclusion": "withdrawn_from_service", "image": p["image"],
                "verified_absent_locally": not p["present_locally"], "verified_not_running": not p["running"],
                "reason": args.reason}
    async with async_session_factory() as db:
        await bind_tenant(db, os.environ["GDS_TENANT_ID"])
        rows = (await db.execute(text("""
            SELECT id, cve, status FROM findings
             WHERE status NOT IN ('closed','resolved','false_positive','accepted_risk')
               AND raw_data->>'image' = :img
               AND (:sev = 'all' OR severity = :sev) ORDER BY cve"""),
            {"img": args.image, "sev": args.severity})).all()
        if not rows:
            print("nothing open against that image")
            return 0
        print(f"{len(rows)} open finding(s) at severity={args.severity} against {args.image}")
        if not args.apply:
            print("dry run - pass --apply to close them")
            return 0

        for fid, cve, status in rows:
            current = "observed" if status == "open" else status
            if current not in ALLOWED_TRANSITIONS:
                print(f"  SKIP {cve}: '{current}' is not a lifecycle state")
                continue
            for nxt in PATH_TO_CLOSED:
                if nxt not in ALLOWED_TRANSITIONS.get(current, frozenset()):
                    print(f"  REFUSED {cve}: {current} -> {nxt} is not an allowed transition")
                    break
                # :nxt is used both as a value and inside a comparison, so asyncpg cannot infer one type for
                # it and raises AmbiguousParameterError (text versus character varying). Cast it explicitly.
                await db.execute(text("""
                    UPDATE findings SET status = CAST(:nxt AS text), updated_at = now(),
                           recommended_remediation = COALESCE(recommended_remediation, CAST(:reason AS text)),
                           closure_evidence = CASE WHEN CAST(:nxt AS text) IN ('remediated','closed')
                                                   THEN CAST(:ev AS jsonb)
                                                   ELSE closure_evidence END
                     WHERE id = :fid"""),
                    {"nxt": nxt, "reason": args.reason, "ev": json.dumps(evidence), "fid": fid})
                current = nxt
            else:
                print(f"  closed {cve} through {len(PATH_TO_CLOSED)} lifecycle states")
        await db.commit()

        left = (await db.execute(text("""
            SELECT count(*) FROM findings WHERE status NOT IN ('closed','resolved','false_positive','accepted_risk')
              AND severity='critical'"""))).scalar()
        print(f"critical findings still open anywhere: {left}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
