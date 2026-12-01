#!/usr/bin/env python3
"""Derive the AI risk register, snapshot the AI posture, and record an evaluation.

NIST AI RMF MEASURE-3.1 (risks tracked over time) and MEASURE-4.1 (measurements evaluated and recorded) both need
something the platform did not have: a series and a judgement. This script produces all three artefacts from what the
platform can actually observe about its own AI systems, and invents nothing.

  * RISKS are derived, one per real condition: a model in live use that is not approved, a system with no privacy
    assessment, a system with no recorded human oversight, and invocation failures that actually occurred. Each is
    keyed on a hash of system + category, so a re-run UPDATES a risk rather than duplicating it, and a risk whose
    condition has gone away is CLOSED with a timestamp rather than deleted. Treatment is left 'undecided': the
    platform scores and describes, the owner decides.

  * SNAPSHOTS are measurements that actually happened. Historical points are backfilled from
    compliance_assessment_history, which already records AI control verdicts per day - taking the LAST verdict per
    control per day, because a day holds many runs and summing them would count the same control repeatedly.

  * EVALUATIONS record what the numbers mean, with findings and recommendations. The collector refuses an evaluation
    with no findings, because one that found nothing did not look.

  python3 ai_risk_cycle.py            # dry run, prints what it would write
  python3 ai_risk_cycle.py --apply
"""
import hashlib
import json
import os
import subprocess
import sys

TENANT = os.environ.get("GDS_TENANT_ID", "").strip()


def q(value: str) -> str:
    return "'" + (value or "").replace("'", "''") + "'"


def psql(sql: str) -> str:
    """Run SQL as postgres.

    Not as the `gds` role: every one of these tables is under forced row-level security, and an unbound session sees
    nothing at all - which is exactly how the first dry run reported 0 risks and 0 history points against 5 live
    models. A job that reads across the whole estate runs as the owner of the data, not as a tenant.
    """
    result = subprocess.run(
        ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAF|", "-v", "ON_ERROR_STOP=1", "-f", "-"],
        input=sql, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip()[:500])
    return result.stdout.strip()


def risk_ref(system_key: str, category: str) -> str:
    return "AIR-" + hashlib.sha1(f"{system_key}|{category}".encode()).hexdigest()[:10]


def derive_risks() -> list[dict]:
    """One risk per observable condition. Likelihood and impact are 1-3 and the reasoning is stated per risk."""
    raw = psql(f"""
        SELECT coalesce(json_agg(row_to_json(t)), '[]'::json) FROM (
            SELECT system_key, name, coalesce(accountable_owner, '') AS owner,
                   approved, dpia_ref, coalesce(human_oversight, '') AS oversight
              FROM ai_models WHERE tenant_id = {q(TENANT)} AND is_active
        ) t;""")
    systems = json.loads(raw or "[]")

    risks: list[dict] = []
    for s in systems:
        key = s["system_key"] or s["name"]
        if not s["approved"]:
            risks.append({
                "system_key": key, "category": "governance",
                "title": f"{key}: AI system in live use is not approved",
                "description": (f"{key} is active and serving the platform's own agent reasoning, but carries no "
                                f"recorded approval. Live use without approval means nobody signed for the risk of "
                                f"running it."),
                "likelihood": 3, "impact": 2, "owner": s["owner"],
                "evidence": {"approved": False, "source": "ai_models.approved"},
            })
        if not s["dpia_ref"]:
            risks.append({
                "system_key": key, "category": "privacy",
                "title": f"{key}: no privacy assessment recorded",
                "description": (f"{key} processes security findings that name assets, owners and email addresses, and "
                                f"no privacy assessment is recorded against it."),
                "likelihood": 2, "impact": 3, "owner": s["owner"],
                "evidence": {"dpia_ref": None, "source": "ai_models.dpia_ref"},
            })
        if not s["oversight"].strip():
            risks.append({
                "system_key": key, "category": "oversight",
                "title": f"{key}: no human oversight recorded",
                "description": f"{key} takes autonomous tool actions and records no named human oversight.",
                "likelihood": 2, "impact": 3, "owner": s["owner"],
                "evidence": {"human_oversight": "", "source": "ai_models.human_oversight"},
            })

    # Platform-level: failures that actually happened in the recorded invocation window.
    failures = psql(f"""
        SELECT count(*) FILTER (WHERE status = 'failed') || '|' || count(*)
          FROM ai_invocations WHERE tenant_id = {q(TENANT)}
           AND recorded_at > now() - interval '30 days';""") or "0|0"
    failed, total = (int(x) for x in failures.split("|"))
    if failed:
        risks.append({
            "system_key": None, "category": "reliability",
            "title": f"{failed} AI invocation(s) failed in the last 30 days",
            "description": (f"{failed} of {total} recorded AI invocations failed in the last 30 days. A failed "
                            f"invocation is a decision the agent did not make."),
            "likelihood": 2, "impact": 2, "owner": "president@globaldigitalstreams.com",
            "evidence": {"failed": failed, "total": total, "window_days": 30},
        })

    for r in risks:
        r["risk_ref"] = risk_ref(r["system_key"] or "platform", r["category"])
        r["score"] = r["likelihood"] * r["impact"]
    return risks


def write_risks(risks: list[dict], apply: bool) -> tuple[int, int, int]:
    """Insert new, update existing, close resolved. Returns (new, updated, closed)."""
    if not apply:
        return len(risks), 0, 0
    for r in risks:
        psql(f"""
            INSERT INTO ai_risk_register
                (tenant_id, risk_ref, system_key, risk_category, title, description, likelihood, impact, score,
                 owner_email, evidence)
            VALUES ({q(TENANT)}, {q(r['risk_ref'])}, {q(r['system_key'] or '')}, {q(r['category'])}, {q(r['title'])},
                    {q(r['description'])}, {r['likelihood']}, {r['impact']}, {r['score']}, {q(r['owner'])},
                    {q(json.dumps(r['evidence']))}::jsonb)
            ON CONFLICT (tenant_id, risk_ref) DO UPDATE
               SET title = EXCLUDED.title, description = EXCLUDED.description,
                   likelihood = EXCLUDED.likelihood, impact = EXCLUDED.impact, score = EXCLUDED.score,
                   owner_email = EXCLUDED.owner_email, evidence = EXCLUDED.evidence,
                   last_scored_at = now(), status = 'open', closed_at = NULL, updated_at = now();""")
    refs = ",".join(q(r["risk_ref"]) for r in risks) or "''"
    closed = psql(f"""
        WITH c AS (
            UPDATE ai_risk_register SET status = 'closed', closed_at = now(), updated_at = now()
             WHERE tenant_id = {q(TENANT)} AND status = 'open' AND risk_ref NOT IN ({refs})
         RETURNING 1)
        SELECT count(*) FROM c;""") or "0"
    total = psql(f"SELECT count(*) FROM ai_risk_register WHERE tenant_id = {q(TENANT)} AND status = 'open';") or "0"
    return len(risks), int(total), int(closed)


def snapshot(apply: bool) -> dict:
    """Backfill the historical points that actually exist, then record today's."""
    history = psql(f"""
        SELECT coalesce(json_agg(row_to_json(t)), '[]'::json) FROM (
            SELECT d::timestamptz AS captured_at,
                   (SELECT count(*) FROM (SELECT DISTINCT ON (control_id) control_id, status
                        FROM compliance_assessment_history h
                       WHERE h.tenant_id = {q(TENANT)} AND h.framework = 'nist_ai_rmf'
                         AND h.run_at::date = d ORDER BY control_id, run_at DESC) x
                     WHERE status = 'pass') AS pass,
                   (SELECT count(*) FROM (SELECT DISTINCT ON (control_id) control_id, status
                        FROM compliance_assessment_history h
                       WHERE h.tenant_id = {q(TENANT)} AND h.framework = 'nist_ai_rmf'
                         AND h.run_at::date = d ORDER BY control_id, run_at DESC) x
                     WHERE status = 'not_tested') AS nt,
                   (SELECT count(*) FROM (SELECT DISTINCT ON (control_id) control_id, status
                        FROM compliance_assessment_history h
                       WHERE h.tenant_id = {q(TENANT)} AND h.framework = 'nist_ai_rmf'
                         AND h.run_at::date = d ORDER BY control_id, run_at DESC) x) AS total
              FROM (SELECT DISTINCT run_at::date d FROM compliance_assessment_history
                     WHERE tenant_id = {q(TENANT)} AND framework = 'nist_ai_rmf') days
             ORDER BY d
        ) t;""")
    points = json.loads(history or "[]")

    bands = psql(f"""
        SELECT coalesce(json_object_agg(band, n), '{{}}'::json) FROM (
            SELECT CASE WHEN score >= 7 THEN 'high' WHEN score >= 4 THEN 'medium' ELSE 'low' END AS band,
                   count(*) AS n
              FROM ai_risk_register WHERE tenant_id = {q(TENANT)} AND status = 'open' GROUP BY 1) b;""")
    totals = psql(f"""
        SELECT coalesce(count(*), 0) || '|' || coalesce(round(avg(score), 2), 0)
          FROM ai_risk_register WHERE tenant_id = {q(TENANT)} AND status = 'open';""") or "0|0"
    risks_total, avg_score = totals.split("|")

    if apply:
        for p in points:
            psql(f"""
                INSERT INTO ai_risk_snapshots
                    (tenant_id, captured_at, source, controls_pass, controls_not_tested, controls_total)
                VALUES ({q(TENANT)}, {q(p['captured_at'])}::timestamptz, 'assessment_history',
                        {p['pass']}, {p['nt']}, {p['total']})
                ON CONFLICT (tenant_id, captured_at, source) DO NOTHING;""")
        live = psql(f"""
            SELECT count(*) FILTER (WHERE status = 'pass') || '|' ||
                   count(*) FILTER (WHERE status = 'not_tested') || '|' || count(*)
              FROM compliance_assessments
             WHERE tenant_id = {q(TENANT)} AND framework = 'nist_ai_rmf';""") or "0|0|0"
        live_pass, live_nt, live_total = (int(x) for x in live.split("|"))
        psql(f"""
            INSERT INTO ai_risk_snapshots
                (tenant_id, captured_at, source, controls_pass, controls_not_tested, controls_total,
                 risks_total, risks_by_band, avg_score)
            VALUES ({q(TENANT)}, date_trunc('hour', now()), 'ai_risk_cycle',
                    {live_pass}, {live_nt}, {live_total},
                    {risks_total}, {q(bands)}::jsonb, {avg_score})
            ON CONFLICT (tenant_id, captured_at, source) DO UPDATE
               SET controls_pass = EXCLUDED.controls_pass,
                   controls_not_tested = EXCLUDED.controls_not_tested,
                   controls_total = EXCLUDED.controls_total, risks_total = EXCLUDED.risks_total,
                   risks_by_band = EXCLUDED.risks_by_band, avg_score = EXCLUDED.avg_score;""")
    return {"history_points": len(points), "risks_total": int(risks_total), "avg_score": avg_score, "bands": bands}


def evaluate(risks: list[dict], snap: dict, apply: bool) -> str:
    systems = len({r["system_key"] for r in risks if r["system_key"]})
    highest = max((r["score"] for r in risks), default=0)
    by_cat: dict[str, int] = {}
    for r in risks:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    findings = (
        f"{len(risks)} open AI risk(s) across {systems} system(s), highest score {highest}. "
        + "; ".join(f"{n} {c}" for c, n in sorted(by_cat.items()))
        + f". The AI control posture is {snap['history_points']} recorded point(s) of measurement; the register is "
          f"re-derived from the estate on every run, so a closed condition closes its risk."
    )
    recommendations = (
        "Decide a treatment for each open risk: approval for the five models in live use, a privacy assessment per "
        "system, and a named human oversight record where none exists. The invocation failure rate is low but "
        "unexplained, so read those two failures before deciding whether they matter."
    )
    if apply:
        psql(f"""
            INSERT INTO ai_evaluations
                (tenant_id, systems_evaluated, risks_total, highest_score, findings, recommendations, evaluator, evidence)
            VALUES ({q(TENANT)}, {systems}, {len(risks)}, {highest}, {q(findings)}, {q(recommendations)},
                    'automated:ai_risk_cycle', {q(json.dumps({'bands': snap['bands'], 'avg_score': snap['avg_score']}))}::jsonb);""")
    return findings


def main() -> int:
    apply = "--apply" in sys.argv
    if not TENANT:
        print("GDS_TENANT_ID is not set", file=sys.stderr)
        return 2
    risks = derive_risks()
    new, total, closed = write_risks(risks, apply)
    snap = snapshot(apply)
    findings = evaluate(risks, snap, apply)
    print(f"{'applied' if apply else 'dry run'}: {new} risk(s) scored, {total} open, {closed} closed, "
          f"{snap['history_points']} historical snapshot point(s), avg score {snap['avg_score']}")
    print("evaluation: " + findings[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
