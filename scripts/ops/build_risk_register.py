#!/usr/bin/env python3
"""Derive the risk register from the live estate, and record the evidence behind every score.

Deterministic by design: the same findings always produce the same likelihood, impact and score, so a risk can be
re-derived and argued with rather than trusted. See docs/security/risk-management-framework.md.

Two rules this script must not break:
  * a re-score never overwrites a management decision - treatment, treatment_plan and owner_email are set on INSERT
    only, because the point of a register is that a human decided something and the platform remembers it;
  * a register that stops refreshing is a stale register, so every run stamps last_scored_at and closes rows whose
    asset no longer carries an open finding.
"""
import asyncio
import hashlib
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, "/opt/gds-os/apps/api")
from sqlalchemy import text

from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

SEVERITY_IMPACT = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}
TERMINAL = ("closed", "remediated", "rejected")


def likelihood(kev, max_epss, max_cvss):
    """Likelihood from exploitation evidence, never from severity alone.

    Severity says how bad a defect would be if used. It says nothing about whether anyone is using it, so KEV and
    EPSS lead and CVSS is only a fallback.
    """
    if int(kev or 0) > 0:
        return 5, f"{int(kev)} finding(s) are listed in CISA KEV, so exploitation is observed, not theoretical"
    epss = float(max_epss or 0)
    if epss >= 0.10:
        return 4, f"EPSS reaches {epss:.3f}: exploitation is more likely than not within 30 days"
    if epss >= 0.01:
        return 3, f"EPSS reaches {epss:.3f}: exploitation is plausible but not expected"
    cvss = float(max_cvss or 0)
    if cvss >= 7.0:
        return 3, f"highest CVSS is {cvss:.1f} with no EPSS or KEV signal recorded"
    return 2, "no KEV listing, EPSS below 0.01 and no CVSS above 7.0"


def impact(critical, high, medium, low, public):
    if critical:
        score, why = 5, f"{critical} critical finding(s) present"
    elif high:
        score, why = 4, f"{high} high finding(s) present"
    elif medium:
        score, why = 3, f"{medium} medium finding(s) present"
    elif low:
        score, why = 2, f"{low} low finding(s) present"
    else:
        score, why = 1, "only informational findings present"
    if public and score < 5:
        score += 1
        why += "; raised one point because the asset answers on a public URL"
    return score, why


def review_window(score):
    if score >= 12:
        return 30, "score 12 or above"
    if score >= 6:
        return 90, "score 6 to 11"
    return 180, "score 5 or below"


def risk_ref(category, asset):
    return "RR-" + hashlib.sha256(f"{category}|{asset}".encode()).hexdigest()[:12]


def merge_group(groups, category, source_type, asset, counts, ids):
    """Add a (source, asset) group to the plan, merging with any group that hashes to the same risk reference.

    A risk is keyed on a hash of (category, asset), so two sources on one asset collide. Letting the UPSERT decide
    which one survives lost nine findings on 2 Dec 2026 while the register looked complete, so the merge is explicit
    and the id list is the union of both.
    """
    ref = risk_ref(category, asset)
    g = groups.get(ref)
    if g is None:
        groups[ref] = {"category": category, "source_type": source_type, "asset": asset,
                       "counts": dict(counts), "ids": list(ids)}
        return groups[ref]
    for k in ("crit", "high", "med", "low", "info", "kev"):
        g["counts"][k] = int(g["counts"].get(k) or 0) + int(counts.get(k) or 0)
    for k in ("max_cvss", "max_epss"):
        a, b = g["counts"].get(k), counts.get(k)
        g["counts"][k] = max([x for x in (a, b) if x is not None], default=None)
    g["ids"].extend(ids)
    return g


def build_row(category, source_type, asset, counts, ids, owner, today):
    crit = int(counts["crit"] or 0)
    high = int(counts["high"] or 0)
    med = int(counts["med"] or 0)
    low = int(counts["low"] or 0)
    info = int(counts["info"] or 0)
    kev = int(counts["kev"] or 0)
    max_cvss = float(counts["max_cvss"]) if counts["max_cvss"] is not None else None
    max_epss = float(counts["max_epss"]) if counts["max_epss"] is not None else None
    public = str(asset).lower().startswith("http")
    lik, lik_why = likelihood(kev, max_epss, max_cvss)
    imp, imp_why = impact(crit, high, med, low, public)
    score = lik * imp
    days, band = review_window(score)
    total = crit + high + med + low + info
    sev_word = ("critical" if crit else "high" if high else "medium" if med else "low" if low else "informational")
    rationale = (
        f"{total} open {sev_word} finding(s) on {asset}. Likelihood {lik}: {lik_why}. Impact {imp}: {imp_why}. "
        f"Inherent score {score} of 25, reviewed every {days} days because the {band}. "
        f"Owner defaults to the management body until this risk is delegated, and the treatment decision is "
        f"deliberately left undecided: the platform scores the risk, the owner decides what to do about it."
    )
    return {
        "ref": risk_ref(category, asset),
        "title": f"{total} open {sev_word} finding(s) on {asset}",
        "cat": category,
        "stype": source_type,
        "sids": json.dumps(ids),
        "asset": str(asset)[:500],
        "lik": lik,
        "imp": imp,
        "score": score,
        "owner": owner,
        "why": rationale,
        "review": today + timedelta(days=days),
        "n": total,
        "cvss": max_cvss,
        "epss": max_epss,
        "kev": kev,
    }


UPSERT = text("""
    INSERT INTO risk_register
        (tenant_id, risk_ref, title, category, source_type, source_ids, asset, likelihood, impact,
         inherent_score, owner_email, rationale, review_date, finding_count, max_cvss, epss_max, kev_count,
         last_scored_at)
    VALUES
        (:tenant, :ref, :title, :cat, :stype, CAST(:sids AS jsonb), :asset, :lik, :imp,
         :score, :owner, :why, CAST(:review AS date), :n, :cvss, :epss, :kev,
         CAST(:rs AS timestamptz))
    ON CONFLICT (tenant_id, risk_ref) DO UPDATE SET
        title = EXCLUDED.title,
        source_ids = EXCLUDED.source_ids,
        likelihood = EXCLUDED.likelihood,
        impact = EXCLUDED.impact,
        inherent_score = EXCLUDED.inherent_score,
        rationale = EXCLUDED.rationale,
        review_date = CASE WHEN risk_register.status = 'closed' THEN EXCLUDED.review_date
                           ELSE risk_register.review_date END,
        finding_count = EXCLUDED.finding_count,
        max_cvss = EXCLUDED.max_cvss,
        epss_max = EXCLUDED.epss_max,
        kev_count = EXCLUDED.kev_count,
        last_scored_at = EXCLUDED.last_scored_at,
        status = CASE WHEN risk_register.status = 'closed' THEN 'open' ELSE risk_register.status END
""")


async def main(apply):
    tenant = os.environ.get("GDS_TENANT_ID")
    if not tenant:
        print("GDS_TENANT_ID is not set; refusing to guess which tenant owns the register")
        return 2

    async with async_session_factory() as db:
        await bind_tenant(db, tenant)

        owner = (await db.execute(text(
            "SELECT u.email FROM users u JOIN roles r ON r.id = u.role_id "
            "WHERE u.is_active AND r.name = 'platform_owner' ORDER BY u.email LIMIT 1"))).scalar()
        if not owner:
            owner = (await db.execute(text(
                "SELECT email FROM users WHERE is_active ORDER BY email LIMIT 1"))).scalar()
        if not owner:
            print("no active account can own a risk; refusing to invent an owner")
            return 3

        run_start = (await db.execute(text("SELECT now()"))).scalar()
        today = (await db.execute(text("SELECT current_date"))).scalar()

        sf = (await db.execute(text("""
            SELECT coalesce(target, '(unattributed)') AS asset,
                   count(*) AS n,
                   max(cvss) AS max_cvss,
                   max(epss) AS max_epss,
                   count(*) FILTER (WHERE kev_listed) AS kev,
                   count(*) FILTER (WHERE severity = 'critical') AS crit,
                   count(*) FILTER (WHERE severity = 'high') AS high,
                   count(*) FILTER (WHERE severity = 'medium') AS med,
                   count(*) FILTER (WHERE severity = 'low') AS low,
                   count(*) FILTER (WHERE severity = 'info') AS info,
                   string_agg(id::text, ',') AS ids
            FROM security_findings
            WHERE status = 'open'
            GROUP BY 1
        """))).all()

        # THE ASSET, NOT THE SCANNER. This store carries no asset column, and the first version grouped by `source`,
        # so 93 container and pentest findings were recorded as "risks on trivy_pentest" and "risks on
        # semgrep_pentest" - a scanner name where a risk belongs to an asset. Measured 2 Dec 2026, the store does
        # carry the asset in three places, so it is derived in a stated precedence and only falls back to the
        # scanner when the store genuinely does not say: the endpoint a pentest reached, the path a semgrep rule
        # matched, the target file in a trivy external_id (trivy:<target>:<cve>:<package>), then the external_id, and
        # CSPM policy findings are attributed to the cloud account they describe. The path is checked BEFORE the
        # external_id because a semgrep id is semgrep:<check_id>:<path>:<line>, so segment 2 is the RULE, not the
        # file - measured 2 Dec 2026, the wrong order filed 30 findings against a rule name.
        fd = (await db.execute(text("""
            SELECT asset, source, count(*) AS n,
                   max(cvss) AS max_cvss,
                   max(epss) AS max_epss,
                   count(*) FILTER (WHERE kev_listed) AS kev,
                   count(*) FILTER (WHERE severity = 'critical') AS crit,
                   count(*) FILTER (WHERE severity = 'high') AS high,
                   count(*) FILTER (WHERE severity = 'medium') AS med,
                   count(*) FILTER (WHERE severity = 'low') AS low,
                   count(*) FILTER (WHERE severity = 'info') AS info,
                   string_agg(id::text, ',') AS ids
            FROM (
                SELECT source, cvss, epss, kev_listed, severity, id,
                       CASE
                         WHEN source = 'cspm' THEN 'AWS account (cspm policies)'
                         ELSE coalesce(
                           nullif(split_part(split_part(regexp_replace(
                             coalesce(raw_data->'finding'->>'endpoint', ''),
                             '^[a-zA-Z][a-zA-Z0-9+.-]*://', ''), '/', 1), ':', 1), ''),
                           nullif(raw_data->>'path', ''),
                           nullif(split_part(nullif(external_id, ''), ':', 2), ''),
                           nullif(external_id, ''),
                           '(unattributed: ' || coalesce(source, 'unknown') || ')'
                         )
                       END AS asset
                FROM findings
                WHERE status NOT IN ('closed', 'remediated', 'rejected')
            ) x
            GROUP BY 1, 2
        """))).all()

        # GROUPS ARE MERGED BY RISK REFERENCE BEFORE ANY ROW IS BUILT. A risk is keyed on a hash of
        # (category, asset), so two sources landing on the same asset produced the same reference and the UPSERT
        # overwrote the first with the second - measured 2 Dec 2026, nine findings were carried by no risk at all
        # while the register looked complete. Accumulating the counts and the id list first makes the merge explicit
        # instead of letting a database write decide which group survives.
        groups: dict[str, dict] = {}

        for asset, n, max_cvss, max_epss, kev, crit, high, med, low, info, ids in sf:
            merge_group(groups, "vulnerability", "security_findings", asset,
                       {"max_cvss": max_cvss, "max_epss": max_epss, "kev": kev, "crit": crit,
                        "high": high, "med": med, "low": low, "info": info},
                       [f"sf:{i}" for i in str(ids).split(",") if i])
        for asset, source, n, max_cvss, max_epss, kev, crit, high, med, low, info, ids in fd:
            merge_group(groups, "cloud" if source == "cspm" else "vulnerability", "findings", asset,
                       {"max_cvss": max_cvss, "max_epss": max_epss, "kev": kev, "crit": crit,
                        "high": high, "med": med, "low": low, "info": info},
                       [f"f:{i}" for i in str(ids).split(",") if i])

        plan = [build_row(g["category"], g["source_type"], g["asset"], g["counts"],
                          sorted(set(g["ids"])), owner, today) for g in groups.values()]

        if not plan:
            print("no open findings, so the register has nothing to carry")
            return 0

        plan.sort(key=lambda p: (-p["score"], p["asset"]))
        covered = sum(p["n"] for p in plan)
        print(f"{len(plan)} risk(s) from {covered} open finding(s), owner {owner}")
        for p in plan[:8]:
            print(f"  {p['ref']}  {p['score']:>2}/25  L{p['lik']} I{p['imp']}  {p['asset'][:52]}  ({p['n']})")
        if len(plan) > 8:
            print(f"  ... and {len(plan) - 8} more")

        if not apply:
            print("dry run - pass --apply to write")
            return 0

        for p in plan:
            p["tenant"] = tenant
            p["rs"] = run_start
        await db.execute(UPSERT, plan)

        closed = await db.execute(text(
            "UPDATE risk_register SET status = 'closed' "
            "WHERE status <> 'closed' AND last_scored_at < CAST(:rs AS timestamptz)"), {"rs": run_start})

        stats = (await db.execute(text("""
            SELECT count(*) FILTER (WHERE status <> 'closed'),
                   coalesce(sum(finding_count) FILTER (WHERE status <> 'closed'), 0),
                   count(*) FILTER (WHERE status <> 'closed' AND treatment = 'undecided'),
                   count(*) FILTER (WHERE status <> 'closed' AND inherent_score >= 12)
            FROM risk_register
        """))).one()

        open_findings = (await db.execute(text(
            "SELECT count(*) FROM security_findings WHERE status = 'open'"))).scalar()
        container_open = (await db.execute(text(
            "SELECT count(*) FROM findings WHERE status NOT IN ('closed', 'remediated', 'rejected')"))).scalar()

        # THE SELF-CHECK COMPARES IDENTITIES, NOT COUNTS. Counting cannot hold while the estate is being written to:
        # measured 2 Dec 2026 a run carried 687 of 696 because nine findings landed mid-run, and the count test
        # called a correct register broken. This asks the only question that matters - is any finding that existed
        # BEFORE this run carried by no open risk - and names the ones that are not.
        uncovered = (await db.execute(text("""
            WITH carried AS (
                SELECT DISTINCT v AS k FROM risk_register r, jsonb_array_elements_text(r.source_ids) v
                WHERE r.status <> 'closed'
            ), live AS (
                SELECT 'sf:'||id::text AS k, detected_at AS born FROM security_findings WHERE status='open'
                UNION ALL
                SELECT 'f:'||id::text, created_at FROM findings
                WHERE status NOT IN ('closed','remediated','rejected')
            )
            SELECT count(*) || '|' || coalesce(string_agg(l.k, ','), '')
            FROM (SELECT * FROM live WHERE born <= CAST(:rs AS timestamptz)) l
            WHERE NOT EXISTS (SELECT 1 FROM carried c WHERE c.k = l.k)
        """), {"rs": run_start})).one()
        unc_n, unc_ids = int(str(uncovered[0]).split("|")[0]), (str(uncovered[0]).split("|") + [""])[1]

        await db.commit()

        print(f"written: {stats[0]} open risk(s) carrying {stats[1]} finding(s); "
              f"{stats[2]} awaiting a treatment decision; {stats[3]} scored 12 or above")
        print(f"closed: {closed.rowcount} risk(s) whose findings are gone")
        print(f"estate at scoring: {open_findings + container_open} open finding(s), register carries {stats[1]}")
        if unc_n:
            print(f"MISMATCH: {unc_n} finding(s) that existed before this run are carried by no open risk: "
                  f"{unc_ids[:200]}")
            return 1
        print("coverage: every open finding that existed before this run is carried by an open risk")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main("--apply" in sys.argv)))
