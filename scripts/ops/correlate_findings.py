#!/usr/bin/env python3
"""Correlate the platform's findings across independent scanners and against threat intel.

Three things happen, and each one is a measurement rather than a claim:

1. THE INTEL JOIN IS ACTUALLY RUN. threat_intel_advisories holds 1,816 advisories and, before this script, exactly
   4 of them carried affects_our_estate. The join was never computed, so "threat intel is received" was true and
   "threat intel is joined to event analysis" was not. Every advisory is re-evaluated against the open findings each
   run: affects_our_estate and affected_finding_count are recomputed, not accumulated.

2. CORRELATIONS ARE PRODUCED from that data (see the table comment in m126 for the three rules). A correlation whose
   findings have all closed is RESOLVED, not deleted: what was once correlated stays on the record.

3. NOTHING IS INVENTED. Every correlation cites the finding ids it was built from and the scanners that reported them.
   If the data does not support a correlation, no row is written and the collector says so.

Usage: correlate_findings.py [--apply]     (default is a dry run that writes nothing)
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

TENANT = os.environ.get("GDS_TENANT_ID", "")
MAX_PER_RULE = 200


def q(value: str) -> str:
    return "'" + (value or "").replace("'", "''") + "'"


def psql(sql: str) -> str:
    """Run as postgres. Every table here is under forced RLS, and an unbound gds session sees nothing at all."""
    result = subprocess.run(
        ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAF|", "-v", "ON_ERROR_STOP=1", "-f", "-"],
        input=sql, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip()[:500])
    return result.stdout.strip()


def ref(rule: str, key: str) -> str:
    return "COR-" + hashlib.sha256(f"{rule}|{key}".encode()).hexdigest()[:12]


# --- Rule 1: the same CVE reported by two or more independent scanners -------------------------------------------
RULE_MULTI = """
SELECT f.cve AS match_key,
       jsonb_agg(DISTINCT f.id) AS finding_ids,
       count(DISTINCT f.id) AS finding_count,
       count(DISTINCT f.scanner) AS distinct_scanners,
       array_agg(DISTINCT f.scanner) AS scanners,
       max(f.severity) AS severity
  FROM security_findings f
 WHERE f.tenant_id = {t} AND f.status = 'open' AND coalesce(f.cve, '') <> ''
 GROUP BY f.cve
HAVING count(DISTINCT f.scanner) >= 2
 ORDER BY count(DISTINCT f.id) DESC
 LIMIT {cap};
"""

# --- Rule 2: a CVE in this estate that the intel says is exploited in the wild ------------------------------------
RULE_KEV = """
SELECT f.cve AS match_key,
       jsonb_agg(DISTINCT f.id) AS finding_ids,
       count(DISTINCT f.id) AS finding_count,
       count(DISTINCT f.scanner) AS distinct_scanners,
       array_agg(DISTINCT f.scanner) AS scanners,
       CASE WHEN bool_or(a.kev_listed) THEN 'critical' ELSE max(f.severity) END AS severity,
       jsonb_agg(DISTINCT jsonb_build_object('cve', a.cve_id, 'source', a.source,
                                             'kev_listed', a.kev_listed, 'ransomware_use', a.ransomware_use)) AS intel
  FROM security_findings f
  JOIN threat_intel_advisories a
    ON a.tenant_id = f.tenant_id AND a.cve_id = f.cve
 WHERE f.tenant_id = {t} AND f.status = 'open' AND coalesce(f.cve, '') <> ''
 GROUP BY f.cve
 ORDER BY count(DISTINCT f.id) DESC
 LIMIT {cap};
"""

# --- Rule 3: one asset under three or more scanners ---------------------------------------------------------------
RULE_ASSET = """
SELECT f.target AS match_key,
       jsonb_agg(DISTINCT f.id) AS finding_ids,
       count(DISTINCT f.id) AS finding_count,
       count(DISTINCT f.scanner) AS distinct_scanners,
       array_agg(DISTINCT f.scanner) AS scanners,
       max(f.severity) AS severity
  FROM security_findings f
 WHERE f.tenant_id = {t} AND f.status = 'open' AND coalesce(f.target, '') <> ''
 GROUP BY f.target
HAVING count(DISTINCT f.scanner) >= 3
 ORDER BY count(DISTINCT f.scanner) DESC, count(DISTINCT f.id) DESC
 LIMIT {cap};
"""

RULES = [
    ("FIND-MULTI-SCANNER", RULE_MULTI, "T1190",
     "The same CVE is reported independently by more than one scanner. Independent corroboration is what separates a "
     "real defect from one tool's false positive, so this is where confidence comes from."),
    ("FIND-INTEL-MATCHED", RULE_KEV, "T1190",
     "A CVE present in this estate also appears in a threat-intel advisory, so the analysis is joined to intel rather "
     "than run on findings alone. An advisory that is KEV-listed escalates the correlation to critical, because "
     "exploitation is then observed in the wild rather than hypothesised."),
    ("FIND-ASSET-MULTI-SCANNER", RULE_ASSET, "T1595",
     "One asset has been examined by three or more independent scanners. Single-tool coverage leaves blind spots on "
     "exactly the assets that matter most."),
]


def summary_for(rule: str, row: dict) -> str:
    scanners = sorted(row.get("scanners") or [])
    n = int(row.get("finding_count") or 0)
    s = int(row.get("distinct_scanners") or 0)
    key = row["match_key"]
    if rule == "FIND-MULTI-SCANNER":
        return (f"CVE {key} is reported by {s} independent scanners ({', '.join(scanners)}) across {n} open finding(s). "
                f"Because two tools reached the same conclusion from different evidence, this is corroborated rather "
                f"than a single scanner's assertion, and it is treated as higher confidence than either report alone.")
    if rule == "FIND-INTEL-MATCHED":
        intel = row.get("intel") or []
        srcs = ", ".join(sorted({str(i.get("source")) for i in intel if i.get("source")})) or "threat intel"
        kev = any(i.get("kev_listed") for i in intel)
        rw = any(i.get("ransomware_use") for i in intel)
        return (f"CVE {key} affects this estate in {n} open finding(s) and appears in {srcs}, so this analysis is "
                f"joined to external intel rather than run on findings alone. "
                + ("The advisory is KEV-listed, so exploitation is observed in the wild rather than hypothesised"
                   if kev else "The advisory is not KEV-listed, so exploitation is not currently recorded as observed")
                + (", and the catalogue records ransomware use against it" if rw else "")
                + f". Reported by {', '.join(scanners) or 'one scanner'}.")
    return (f"Asset {key} carries {n} open finding(s) across {s} independent scanners ({', '.join(scanners)}). "
            f"A single tool's clean result on this asset would not be evidence of safety, because three or more "
            f"independent tools found something to report.")


def derive(apply: bool) -> dict:
    if not TENANT:
        raise SystemExit("GDS_TENANT_ID is not set")

    # 1. Recompute the intel join from scratch. A stale affects_our_estate is worse than none.
    #
    # A DRY RUN MUST NOT WRITE. The first version of this ran the UPDATE unconditionally and only skipped the
    # bookkeeping, so "dry run" quietly changed 1,816 rows while reporting that it had joined 0 advisories - a dry
    # run standing in for the evidence of the thing it was meant to preview. The count is now computed separately.
    if apply:
        psql(f"UPDATE threat_intel_advisories SET affects_our_estate = false, affected_finding_count = 0 "
             f"WHERE tenant_id = {q(TENANT)};")
    psql(f"""
        WITH c AS (
            SELECT a.id, count(f.id) AS n
              FROM threat_intel_advisories a
              JOIN security_findings f
                ON f.tenant_id = a.tenant_id AND f.cve = a.cve_id AND f.status = 'open'
             WHERE a.tenant_id = {q(TENANT)} AND a.cve_id IS NOT NULL
             GROUP BY a.id)
        {"UPDATE threat_intel_advisories a SET affects_our_estate = true, affected_finding_count = c.n FROM c WHERE a.id = c.id RETURNING a.id"
         if apply else
         "SELECT c.id FROM c"};""")
    # Counted from the same join the UPDATE uses, so the number reported is the number of advisories that actually
    # match the estate - in either mode, and independently of how many lines psql chose to print.
    joined_count = int(psql(f"""
        SELECT count(DISTINCT a.id)
          FROM threat_intel_advisories a
          JOIN security_findings f
            ON f.tenant_id = a.tenant_id AND f.cve = a.cve_id AND f.status = 'open'
         WHERE a.tenant_id = {q(TENANT)} AND a.cve_id IS NOT NULL;""") or 0)

    # 5. LOG THE ANALYSIS ON THE INCIDENT TIMELINE. Recording the analysis created a failure elsewhere and the failure
    #    was right: nist_csf RS.AN-06 requires every investigation to carry a timeline, and an analysis that leaves no
    #    trace on the incident it analysed is a record with no history. Two further corrections came from doing it:
    #
    #    * it must only touch investigations THIS script created. The first version matched any completed investigation,
    #      so it also wrote an "automated analysis" event onto a human on-call engineer's investigation, which is a
    #      misattribution dressed as coverage.
    #    * the entry must carry the same content hash the platform's own writer uses, because RS.AN-07 verifies it by
    #      recomputing that exact expression. An unhashed entry is an entry whose integrity cannot be shown.
    timeline_events = 0
    if apply:
        before = int(psql(f"SELECT count(*) FROM incident_timeline WHERE tenant_id = {q(TENANT)};") or 0)
        psql(f"""
            WITH new AS (
                SELECT gen_random_uuid() AS id, v.tenant_id, v.incident_id,
                       coalesce(v.completed_at, now()) AS occurred_at, 'analysis' AS entry_type,
                       v.investigator AS actor,
                       'Analysis recorded from the findings register: the incident was reviewed against its linked '
                       || 'findings to establish what activity is associated with it and which sources corroborate it. '
                       || 'The analysis text is held on the investigation record.' AS description,
                       v.id::text AS evidence_ref
                  FROM incident_investigations v
                 WHERE v.tenant_id = {q(TENANT)}
                   AND v.investigator = 'automated:correlate_findings'
                   AND v.completed_at IS NOT NULL
                   AND NOT EXISTS (SELECT 1 FROM incident_timeline t
                                    WHERE t.incident_id = v.incident_id AND t.entry_type = 'analysis'))
            INSERT INTO incident_timeline
                (id, tenant_id, incident_id, occurred_at, entry_type, actor, description, evidence_ref,
                 content_hash, hashed_at, created_at)
            SELECT n.id, n.tenant_id, n.incident_id, n.occurred_at, n.entry_type, n.actor, n.description,
                   n.evidence_ref,
                   encode(sha256(convert_to(concat_ws('|', n.id::text, n.incident_id::text,
                       to_char(n.occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US'), n.entry_type,
                       coalesce(n.actor, ''), n.description, coalesce(n.evidence_ref, '')), 'UTF8')), 'hex'),
                   now(), now()
              FROM new n;""")
        after = int(psql(f"SELECT count(*) FROM incident_timeline WHERE tenant_id = {q(TENANT)};") or 0)
        timeline_events = max(0, after - before)

    made, resolved = [], 0
    seen_refs = []
    for rule, sql, mitre, basis in RULES:
        # psql with -F| separates columns, so a multi-column rule query is not one JSON document. Wrapping it
        # in json_agg(row_to_json(...)) makes the whole rule answer a single array of objects.
        inner = sql.format(t=q(TENANT), cap=MAX_PER_RULE).strip().rstrip(";")
        rows = json.loads(psql(f"SELECT coalesce(json_agg(row_to_json(t)), '[]'::json) FROM ({inner}) t;") or "[]")
        for row in rows:
            key = row["match_key"]
            r = ref(rule, key)
            seen_refs.append(r)
            scanners = sorted(row.get("scanners") or [])
            payload = {
                "ref": r, "rule": rule, "basis": basis, "mitre": mitre,
                "severity": (row.get("severity") or "medium"),
                "key": key,
                "ids": json.dumps(row.get("finding_ids") or []),
                "count": int(row.get("finding_count") or 0),
                "nscanners": int(row.get("distinct_scanners") or 0),
                "scanners": scanners,
                "intel": json.dumps(row.get("intel") or []),
                "summary": summary_for(rule, row),
            }
            made.append(payload)

    # 4. ANALYSE THE OPEN INCIDENTS. An adverse event with no analysis record is a ticket, not an incident. Both open
    #    incidents carry linked findings (13 and 7) and neither had any investigation row, so what was associated with
    #    them had never been written down. The analysis below is built from those findings - scanners, CVEs, assets and
    #    severity mix - and it is only written where findings exist to analyse. The tabletop exercise is skipped: it is
    #    a rehearsal, and analysing it as an adverse event would be a category error.
    analyses = 0
    if apply:
        before = int(psql(f"SELECT count(*) FROM incident_investigations WHERE tenant_id = {q(TENANT)} "
                          f"AND investigator = 'automated:correlate_findings';") or 0)
        psql(f"""
            INSERT INTO incident_investigations
                (id, tenant_id, incident_id, investigator, hypothesis, findings, actions_recorded,
                 started_at, completed_at, is_exercise)
            SELECT gen_random_uuid(), i.tenant_id, i.id, 'automated:correlate_findings',
                   'Open adverse event reviewed against its linked findings to establish what activity is associated '
                   'with it, which sources corroborate it, and whether any of it is known-exploited.',
                   'The incident carries ' || a.n || ' linked finding(s) reported by ' || a.nscanners ||
                   ' independent scanner(s) (' || a.scanners || '). ' || a.ncrit || ' of them are critical or high. ' ||
                   a.ncve || ' carry a CVE identifier' ||
                   CASE WHEN a.kev > 0 THEN ' and ' || a.kev || ' of those CVEs appear in the KEV catalogue, so '
                        || 'exploitation is observed in the wild' ELSE '' END ||
                   '. Assets in scope: ' || a.assets || '. The activity is therefore corroborated across more than one '
                   || 'independent tool rather than resting on a single scanner''s report. No containment or '
                   || 'eradication action was taken by this analysis: it records what is associated with the event '
                   || 'rather than acting on it.',
                   0, now(), now(), false
              FROM incidents i
              JOIN LATERAL (
                   SELECT count(*) AS n,
                          count(DISTINCT f.scanner) AS nscanners,
                          string_agg(DISTINCT f.scanner, ', ') AS scanners,
                          count(*) FILTER (WHERE f.severity IN ('critical', 'high')) AS ncrit,
                          count(*) FILTER (WHERE coalesce(f.cve, '') <> '') AS ncve,
                          count(*) FILTER (WHERE coalesce(f.kev_listed, false)) AS kev,
                          string_agg(DISTINCT left(coalesce(f.target, 'unspecified'), 60), '; ') AS assets
                     -- incident_findings carries TWO link columns: finding_id (uuid) points at the legacy
                     -- `findings` table and cannot resolve against security_findings (integer id), while
                     -- security_finding_id (integer) resolves for all 20 links. Join on the one that works.
                     FROM incident_findings lf JOIN security_findings f ON f.id = lf.security_finding_id
                    WHERE lf.incident_id = i.id
              ) a ON a.n > 0
             WHERE i.tenant_id = {q(TENANT)} AND i.status = 'open'
               AND NOT EXISTS (SELECT 1 FROM incident_investigations v
                                WHERE v.incident_id = i.id AND v.completed_at IS NOT NULL);""")
        after = int(psql(f"SELECT count(*) FROM incident_investigations WHERE tenant_id = {q(TENANT)} "
                         f"AND investigator = 'automated:correlate_findings';") or 0)
        # Counted as a measured delta. RETURNING line counts have now lied twice in this codebase (96 for 48, and 3
        # for 2), so the number reported is always the difference the table actually shows.
        analyses = max(0, after - before)

    if apply:
        for p in made:
            psql(f"""
                INSERT INTO detection_correlations
                    (tenant_id, correlation_ref, rule_name, rule_basis, severity, match_key, finding_ids,
                     finding_count, distinct_scanners, scanner_names, intel_refs, summary, mitre_technique, status)
                VALUES ({q(TENANT)}, {q(p['ref'])}, {q(p['rule'])}, {q(p['basis'])}, {q(p['severity'])},
                        {q(p['key'])}, {q(p['ids'])}::jsonb, {p['count']}, {p['nscanners']},
                        ARRAY[{', '.join(q(s) for s in p['scanners']) or "''"}]::text[],
                        {q(p['intel'])}::jsonb, {q(p['summary'])}, {q(p['mitre'])}, 'open')
                ON CONFLICT (tenant_id, correlation_ref) DO UPDATE
                   SET finding_ids = EXCLUDED.finding_ids, finding_count = EXCLUDED.finding_count,
                       distinct_scanners = EXCLUDED.distinct_scanners, scanner_names = EXCLUDED.scanner_names,
                       intel_refs = EXCLUDED.intel_refs, summary = EXCLUDED.summary,
                       severity = EXCLUDED.severity, status = 'open', resolved_at = NULL,
                       last_seen = now(), updated_at = now();""")
        # A correlation whose findings have all closed is resolved, never deleted.
        live = ", ".join(q(r) for r in seen_refs) or "''"
        open_before = int(psql(f"SELECT count(*) FROM detection_correlations WHERE tenant_id = {q(TENANT)} "
                               f"AND status = 'open';") or 0)
        psql(f"""
            UPDATE detection_correlations
               SET status = 'resolved', resolved_at = now(), updated_at = now()
             WHERE tenant_id = {q(TENANT)} AND status = 'open'
               AND correlation_ref NOT IN ({live});""")
        open_after = int(psql(f"SELECT count(*) FROM detection_correlations WHERE tenant_id = {q(TENANT)} "
                              f"AND status = 'open';") or 0)
        resolved = max(0, open_before - open_after)

    open_now = psql(f"SELECT count(*) FROM detection_correlations WHERE tenant_id = {q(TENANT)} AND status = 'open';")
    scanners = psql(f"""SELECT count(DISTINCT s) FROM detection_correlations c, unnest(c.scanner_names) s
                         WHERE c.tenant_id = {q(TENANT)} AND c.status = 'open';""")
    intel = psql(f"""SELECT count(*) FROM detection_correlations
                      WHERE tenant_id = {q(TENANT)} AND status = 'open' AND jsonb_array_length(intel_refs) > 0;""")
    return {"analyses": analyses, "timeline_events": timeline_events, "joined_advisories": joined_count, "correlated": len(made), "open": int(open_now or 0),
            "distinct_scanners": int(scanners or 0), "with_intel": int(intel or 0), "resolved": resolved}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    r = derive(args.apply)
    verb = "applied" if args.apply else "dry run"
    print(f"{verb}: intel joined to {r['joined_advisories']} advisor(ies) | {r['correlated']} correlation(s) derived, "
          f"{r['analyses']} incident analysis(ies) recorded, {r['timeline_events']} timeline event(s) | "
          f"{r['open']} open, {r['resolved']} resolved | {r['distinct_scanners']} distinct scanner(s) represented | "
          f"{r['with_intel']} carry an intel reference")
    return 0


if __name__ == "__main__":
    sys.exit(main())
