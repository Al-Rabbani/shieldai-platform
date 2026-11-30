#!/usr/bin/env python3
"""Pull authoritative threat intelligence and record what was actually received.

Sources: CISA KEV (the authoritative list of vulnerabilities known to be exploited) and FIRST EPSS (probability of
exploitation in the next 30 days). Both are fetched live; a failure is recorded as a failed run rather than being
silently skipped, because "no intel today" and "intel is clean" must never look alike.

Then correlates against the estate: any advisory whose CVE appears in an open finding is flagged, with a count.
"""
import asyncio, datetime, json, os, sys, urllib.request
sys.path.insert(0, "/opt/gds-os/apps/api")
from sqlalchemy import text
from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
EPSS_URL = "https://api.first.org/data/v1/epss"


def as_date(value):
    """asyncpg requires a real date object; the feeds hand back ISO strings."""
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "gds-os-intel/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


async def record_run(db, tenant, source, ok, received=0, stored=0, matches=0, err=None):
    await db.execute(text(
        "INSERT INTO intel_sync_runs (tenant_id, source, succeeded, entries_received, entries_stored, "
        "estate_matches, error_message) VALUES (:t, :s, :ok, :r, :st, :m, :e)"),
        {"t": tenant, "s": source, "ok": ok, "r": received, "st": stored, "m": matches, "e": err})


async def main():
    tenant = os.environ["GDS_TENANT_ID"]
    async with async_session_factory() as db:
        await bind_tenant(db, tenant)

        # --- CISA KEV
        kev_ok, kev_err, kev_rows = False, None, []
        try:
            data = fetch(KEV_URL)
            kev_rows = data.get("vulnerabilities", [])
            kev_ok = len(kev_rows) > 0
            if not kev_ok:
                kev_err = "KEV feed returned no vulnerabilities"
        except Exception as exc:
            kev_err = f"{type(exc).__name__}: {exc}"
        print(f"KEV: received {len(kev_rows)}" + (f" (error: {kev_err})" if kev_err else ""))

        if kev_rows:
            payload = [{
                "t": tenant, "c": v.get("cveID"), "s": "cisa_kev",
                "ti": (v.get("vulnerabilityName") or "")[:300],
                "kd": as_date(v.get("dateAdded")), "dd": as_date(v.get("dueDate")),
                "rw": bool(v.get("knownRansomwareCampaignUse") == "Known"),
            } for v in kev_rows if v.get("cveID")]
            await db.execute(text(
                "INSERT INTO threat_intel_advisories (tenant_id, cve_id, source, title, kev_listed, kev_date_added, "
                "kev_due_date, ransomware_use, fetched_at) VALUES (:t, :c, :s, :ti, true, CAST(:kd AS date), "
                "CAST(:dd AS date), :rw, now()) "
                "ON CONFLICT (tenant_id, cve_id) DO UPDATE SET kev_listed = true, "
                "kev_date_added = EXCLUDED.kev_date_added, kev_due_date = EXCLUDED.kev_due_date, "
                "ransomware_use = EXCLUDED.ransomware_use, fetched_at = now()"), payload)
            await db.commit()
            await bind_tenant(db, tenant)
        await record_run(db, tenant, "cisa_kev", kev_ok, len(kev_rows), len(kev_rows), 0, kev_err)
        await db.commit()
        await bind_tenant(db, tenant)

        # --- EPSS for the CVEs the estate actually carries
        rows = await db.execute(text(
            "SELECT DISTINCT cve FROM security_findings WHERE cve IS NOT NULL AND cve <> ''"))
        cves = [r[0] for r in rows.all()]
        epss_ok, epss_err, scored = False, None, 0
        for i in range(0, len(cves), 100):
            batch = cves[i:i + 100]
            try:
                q = "&".join("cve=" + c for c in batch)
                data = fetch(f"{EPSS_URL}?{q}", timeout=45)
                rows = data.get("data", [])
                epss_ok = True
                if rows:
                    await db.execute(text(
                        "INSERT INTO threat_intel_advisories (tenant_id, cve_id, source, epss_score, epss_percentile, "
                        "fetched_at) VALUES (:t, :c, 'epss', CAST(:sc AS numeric), CAST(:pc AS numeric), now()) "
                        "ON CONFLICT (tenant_id, cve_id) DO UPDATE SET epss_score = EXCLUDED.epss_score, "
                        "epss_percentile = EXCLUDED.epss_percentile, fetched_at = now()"),
                        [{"t": tenant, "c": r.get("cve"), "sc": r.get("epss"), "pc": r.get("percentile")}
                         for r in rows if r.get("cve")])
                    scored += len(rows)
            except Exception as exc:
                epss_err = f"{type(exc).__name__}: {exc}"
        await db.commit()
        await bind_tenant(db, tenant)
        await record_run(db, tenant, "epss", epss_ok, len(cves), scored, 0, epss_err)
        await db.commit()
        await bind_tenant(db, tenant)
        print(f"EPSS: {len(cves)} CVEs in the estate, {scored} scored" + (f" (error: {epss_err})" if epss_err else ""))

        # --- correlate against open findings
        await db.execute(text("""
            UPDATE threat_intel_advisories a
               SET affects_our_estate = m.n > 0, affected_finding_count = m.n
              FROM (SELECT cve, count(*) AS n FROM security_findings
                     WHERE cve IS NOT NULL AND cve <> '' AND status = 'open' GROUP BY cve) m
             WHERE m.cve = a.cve_id AND a.tenant_id = :t"""), {"t": tenant})
        await db.commit()
        await bind_tenant(db, tenant)

        # --- enrich the findings themselves: likelihood and impact stop being theoretical
        await db.execute(text("""
            UPDATE security_findings f
               SET kev_listed = a.kev_listed,
                   kev_date_added = a.kev_date_added,
                   kev_due_date = a.kev_due_date,
                   kev_ransomware_use = a.ransomware_use,
                   epss = coalesce(a.epss_score, f.epss),
                   enrichment_checked_at = now()
              FROM threat_intel_advisories a
             WHERE a.cve_id = f.cve AND a.tenant_id = :t AND f.cve IS NOT NULL AND f.cve <> ''"""),
            {"t": tenant})
        await db.commit()
        await bind_tenant(db, tenant)
        enriched = (await db.execute(text(
            "SELECT count(*) || '|' || count(*) FILTER (WHERE kev_listed) || '|' "
            "|| count(*) FILTER (WHERE epss IS NOT NULL) || '|' "
            "|| count(*) FILTER (WHERE enrichment_checked_at IS NOT NULL) FROM security_findings"))).first()
        e_total, e_kev, e_epss, e_checked = str(enriched[0]).split("|")
        print(f"enrichment - findings={e_total} kev_flagged={e_kev} with_epss={e_epss} checked={e_checked}")

        stats = (await db.execute(text("""
            SELECT count(*) || '|' || count(*) FILTER (WHERE kev_listed) || '|'
                   || count(*) FILTER (WHERE epss_score IS NOT NULL) || '|'
                   || count(*) FILTER (WHERE affects_our_estate) || '|'
                   || coalesce(max(affected_finding_count), 0)
              FROM threat_intel_advisories"""))).first()
        total, kev, epss, affects, maxf = str(stats[0]).split("|")
        print(f"stored - total={total} kev={kev} epss={epss} affecting_estate={affects} "
              f"max_findings_on_one_cve={maxf}")


if __name__ == "__main__":
    asyncio.run(main())
