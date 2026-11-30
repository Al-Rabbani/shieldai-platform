#!/usr/bin/env python3
"""Classify every table in the platform and record the rule that produced the class.

Deterministic: the same table always lands in the same class, so a class can be re-derived and challenged.
See docs/security/data-classification-rules.md.
"""
import asyncio, os, re, sys
sys.path.insert(0, "/opt/gds-os/apps/api")
from sqlalchemy import text
from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

RULES = [
    ("restricted", re.compile(r"password|secret|token|api_key|apikey|private_key|session|email|phone|address|"
                              r"dob|ssn|mfa|credential", re.I),
     "credential material or personal data: a leak here is an incident"),
    ("regulated", re.compile(r"audit|evidence|consent|breach|complian|retention|legal_hold|custody", re.I),
     "regulatory record with statutory retention"),
    ("confidential", re.compile(r"finding|incident|vulnerab|asset|cloud|supplier|risk|threat|intel|attack|"
                                r"scanner|scan|pentest|remediation", re.I),
     "security state: disclosure would help an attacker"),
    ("internal", re.compile(r"mission|agent|workflow|config|registr|metric|telemetry|notification|kernel|memory|"
                            r"knowledge|report|plan|task|user|role|tenant|org", re.I),
     "operational record with no personal or security-sensitive content"),
]


def classify(table, columns):
    haystack = table + " " + " ".join(columns)
    for name, pattern, why in RULES:
        hits = sorted({m.group(0).lower() for m in pattern.finditer(haystack)})
        if hits:
            return name, f"{why} (signals: {', '.join(hits[:6])})", hits[:12]
    return "unclassified", "no rule matched: unmeasured, not assumed harmless", []


async def main(apply):
    async with async_session_factory() as db:
        await bind_tenant(db, os.environ["GDS_TENANT_ID"])
        rows = (await db.execute(text("""
            SELECT c.table_name, array_agg(c.column_name ORDER BY c.ordinal_position)
              FROM information_schema.columns c
              JOIN information_schema.tables t
                ON t.table_schema = c.table_schema AND t.table_name = c.table_name
             WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
             GROUP BY c.table_name ORDER BY c.table_name"""))).all()
        if not rows:
            print("no tables found"); return
        plan, counts = [], {}
        for table, columns in rows:
            cls, why, signals = classify(table, list(columns))
            counts[cls] = counts.get(cls, 0) + 1
            plan.append({"t": table, "c": cls, "r": why, "cols": len(columns), "sig": signals})
        print(f"{len(plan)} tables: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        if not apply:
            print("dry run - pass --apply to write"); return
        for p in plan:
            rc = (await db.execute(text("SELECT count(*) FROM " + '"' + p["t"] + '"'))).scalar()
            p["rc"] = int(rc or 0)
        await db.execute(text("""
            INSERT INTO data_inventory (tenant_id, table_name, classification, rationale, row_count,
                                        column_count, matched_signals, classified_at)
            VALUES (:t_id, :t, :c, :r, :rc, :cols, :sig, now())
            ON CONFLICT (tenant_id, table_name) DO UPDATE
               SET classification = EXCLUDED.classification, rationale = EXCLUDED.rationale,
                   row_count = EXCLUDED.row_count, column_count = EXCLUDED.column_count,
                   matched_signals = EXCLUDED.matched_signals, classified_at = now()"""),
            [{"t_id": os.environ["GDS_TENANT_ID"], "t": p["t"], "c": p["c"], "r": p["r"],
              "rc": p["rc"], "cols": p["cols"], "sig": p["sig"]} for p in plan])
        await db.commit()
        print(f"wrote {len(plan)} rows")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
