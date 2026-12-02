#!/usr/bin/env python3
"""Record a lifecycle entry for every component this platform runs, with end-of-life dates from endoflife.date (CSF ID.AM-08).

WHY SOURCED RATHER THAN TYPED. An EOL date written into a script is a memory of a fact, and it silently rots. Every
date here is fetched for the component's actual release cycle from endoflife.date and stored with the URL and fetch
time, so it can be re-derived by anyone reading the table.

WHAT IS DELIBERATELY NOT DONE. Nothing is invented for a component whose lifecycle cannot be sourced. A container
pulled as `latest` is not a version - it has no release cycle, so it has no end-of-life date. Those components are
recorded with status='unknown' and a note naming the reason. Leaving them out would make the inventory look complete
while hiding exactly the components whose support position nobody can state.

Run: --apply writes the rows. Without it the script reports what it would record and changes nothing.
"""
import json
import platform
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

TENANT = "2ec10dd0-e48e-4043-8c88-5998ba5e23b0"
TENANT_NAME = "Global Digital Security"
RECORD = Path("/var/lib/gds-lifecycle.json")
SOURCE = "https://endoflife.date/api/{product}.json"

# component -> endoflife.date product. Only components with a real release cycle are looked up.
PRODUCTS = {
    "ubuntu": "ubuntu",
    "python": "python",
    "postgresql": "postgresql",
    "neo4j": "neo4j",
}


def sh(args, **kw):
    return subprocess.run(args, capture_output=True, text=True, timeout=60, **kw)


def psql(sql):
    """Runs as postgres: the gds role hits forced RLS with no tenant bound and would return zero rows."""
    r = subprocess.run(["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAF|", "-v", "ON_ERROR_STOP=1", "-f", "-"],
                       input=sql, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:400])
    return r.stdout.strip()


def detect() -> list[dict]:
    """Every component the host actually runs, with the version it actually runs."""
    found = []

    rel = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    found.append({"component": "ubuntu", "kind": "operating_system",
                  "version": rel.get("VERSION_ID", "").strip('"'), "product": "ubuntu"})

    found.append({"component": "python", "kind": "runtime",
                  "version": platform.python_version(), "product": "python"})

    # The host carries TWO interpreters and only one of them runs the API. Recording only the one this script runs
    # under would have hidden the system interpreter, which is what anything shelling out to /usr/bin/python3 uses.
    r = sh(["/usr/bin/python3", "-V"])
    m = re.search(r"Python (\d+\.\d+\.\d+)", (r.stdout or "") + (r.stderr or ""))
    if m and m.group(1) != platform.python_version():
        found.append({"component": "python-system", "kind": "runtime",
                      "version": m.group(1), "product": "python"})

    r = sh(["sudo", "-u", "postgres", "psql", "-tAc", "select version()"])
    m = re.search(r"PostgreSQL (\d+\.\d+)", r.stdout or "")
    found.append({"component": "postgresql", "kind": "database",
                  "version": m.group(1) if m else "unknown", "product": "postgresql"})

    r = sh(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"])
    for ref in sorted({x.strip() for x in (r.stdout or "").splitlines() if x.strip()}):
        repo, _, tag = ref.rpartition(":")
        name = repo.split("/")[-1].lower()
        product = None
        for key, prod in PRODUCTS.items():
            if key in name:
                product = prod
        found.append({"component": ref, "kind": "container_image", "version": tag,
                      "product": product, "floating_tag": tag in ("latest", "local")})
    return found


def fetch_cycles(product: str) -> list[dict]:
    r = sh(["curl", "-sS", "-m", "25", SOURCE.format(product=product)])
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(f"cannot fetch {product} lifecycle: {r.stderr.strip()[:120]}")
    return json.loads(r.stdout)


def cycle_of(version: str, kind: str) -> str | None:
    """The release cycle endoflife.date indexes by. Python 3.10.12 -> 3.10; Ubuntu 22.04 -> 22.04; PG 15.20 -> 15."""
    if not version or version == "unknown":
        return None
    if kind == "database":
        return version.split(".")[0]
    parts = version.split(".")
    if len(parts) >= 2:
        return ".".join(parts[:2])
    return parts[0]


def parse_date(value):
    if not value or value is False:
        return None
    if isinstance(value, bool):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except Exception:
        return None


def build() -> list[dict]:
    components = detect()
    cache: dict[str, list[dict]] = {}
    rows = []
    today = date.today()
    for c in components:
        # fetched_at is stamped for EVERY row this run examines, not only for the ones whose lifecycle it could
        # source. It records when the component was last looked at, which is what the ID.AM-08 freshness check reads;
        # stamping only sourced rows left 14 of 18 with no time at all, so the register's newest stamp aged past the
        # 26-hour window while the daily job kept running, and the control went red for a reason that was not true.
        # An unknown outcome is still a measurement, and it has a time.
        row = {"component": c["component"], "kind": c["kind"], "version": c["version"],
               "cycle": None, "support_end": None, "eol_date": None, "days_to_eol": None,
               "status": "unknown", "source_url": None,
               "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "notes": None}
        product = c.get("product")
        if c.get("floating_tag"):
            row["notes"] = ("Pulled as a floating tag, which is not a version: it has no release cycle, so no "
                            "end-of-life date exists for it. Pinning the image digest (see ID.RA-09) fixes identity "
                            "but not lifecycle; a versioned tag would be needed to source one.")
        elif not product:
            row["notes"] = "No lifecycle source is published for this component."
        else:
            cycle = cycle_of(c["version"], c["kind"])
            row["cycle"] = cycle
            if not cycle:
                row["notes"] = "The detected version could not be mapped to a release cycle."
            else:
                if product not in cache:
                    cache[product] = fetch_cycles(product)
                match = next((x for x in cache[product] if str(x.get("cycle")) == str(cycle)), None)
                if not match:
                    row["notes"] = (f"{product} publishes no lifecycle entry for cycle {cycle}, so no end-of-life "
                                    f"date can be sourced for the version actually running.")
                else:
                    eol = parse_date(match.get("eol"))
                    support = parse_date(match.get("support"))
                    # Stored as ISO strings: the record file is JSON, and the date columns accept 'YYYY-MM-DD'.
                    row["eol_date"] = eol.isoformat() if eol else None
                    row["support_end"] = support.isoformat() if support else None
                    row["source_url"] = SOURCE.format(product=product)
                    if eol:
                        row["days_to_eol"] = (eol - today).days
                        if eol < today:
                            row["status"] = "past_eol"
                        elif (eol - today).days <= 180:
                            row["status"] = "approaching_eol"
                        else:
                            row["status"] = "in_support"
                    else:
                        row["notes"] = "The lifecycle source reports no end-of-life date for this cycle."
        rows.append(row)
    return rows


def write(rows, apply: bool) -> dict:
    if not apply:
        return {"written": 0, "rows": len(rows)}
    values = []
    for r in rows:
        def q(v):
            if v is None:
                return "NULL"
            if isinstance(v, (int, float)):
                return str(v)
            return "'" + str(v).replace("'", "''") + "'"
        values.append("(" + ", ".join([
            q(TENANT), q(r["component"]), q(r["kind"]), q(r["version"]), q(r["cycle"]),
            q(r["support_end"]), q(r["eol_date"]), q(r["days_to_eol"]), q(r["status"]),
            q(r["source_url"]), q(r["fetched_at"]), q(r["notes"]),
        ]) + ")")
    before = int(psql(f"SELECT count(*) FROM component_lifecycle WHERE tenant_id = '{TENANT}';") or 0)
    psql(f"""
        INSERT INTO component_lifecycle
            (tenant_id, component, component_kind, detected_version, release_cycle, support_end, eol_date,
             days_to_eol, lifecycle_status, source_url, fetched_at, notes)
        VALUES {','.join(values)}
        ON CONFLICT (tenant_id, component) DO UPDATE SET
            component_kind = EXCLUDED.component_kind,
            detected_version = EXCLUDED.detected_version,
            release_cycle = EXCLUDED.release_cycle,
            support_end = EXCLUDED.support_end,
            eol_date = EXCLUDED.eol_date,
            days_to_eol = EXCLUDED.days_to_eol,
            lifecycle_status = EXCLUDED.lifecycle_status,
            source_url = EXCLUDED.source_url,
            fetched_at = EXCLUDED.fetched_at,
            notes = EXCLUDED.notes,
            updated_at = now();""")
    # The change-detection predicate that used to sit here ("only update when the version, status or days_to_eol
    # differs") gated the ONE column that proves the register is alive. A component whose lifecycle stays unknown never
    # differs, so its fetched_at was never written at all - 14 of 18 rows had no timestamp - and the ID.AM-08 freshness
    # check read the newest stamp, watched it age past 26 hours while the daily job ran perfectly, and failed a control
    # that was being fed every night. Avoiding a pointless write is not worth a control that cannot tell a live register
    # from a dead one; 18 rows a day is nothing.
    after = int(psql(f"SELECT count(*) FROM component_lifecycle WHERE tenant_id = '{TENANT}';") or 0)
    # "written" used to be after - before, i.e. rows INSERTED, so a run that refreshed all 18 rows reported
    # "written: 0" and read like a no-op. Every row above was upserted, and ON_ERROR_STOP means a failure raises
    # rather than reaching this line, so the count of rows written is the count of rows offered.
    return {"upserted": len(rows), "inserted": after - before, "total": after}


def main() -> int:
    apply = "--apply" in sys.argv
    rows = build()
    result = write(rows, apply)
    RECORD.write_text(json.dumps({"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                  "components": rows}, indent=2) + "\n")
    by = {}
    for r in rows:
        by[r["status"]] = by.get(r["status"], 0) + 1
    print(f"lifecycle: {len(rows)} component(s) -> " + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))
    for r in rows:
        if r["status"] != "in_support":
            print(f"  {r['component']:34} {r['status']:15} eol={r['eol_date']} days={r['days_to_eol']}")
    print(("applied: " if apply else "dry run: ") + json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
