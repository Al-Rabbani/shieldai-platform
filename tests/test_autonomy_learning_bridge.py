#!/usr/bin/env python3
"""A4 bridge acceptance tests — from weights_evidence to a bounded weight change.

Runs with no database, no model and no host:

    python3 tests/test_autonomy_learning_bridge.py

The bridge proof has three parts:
  POSITIVE  a supported verdict with enough engagements moves a weight, bounded
  NEGATIVE  not_yet_measurable and inconclusive learn nothing
  SEAM      the predicted score is never admissible as evidence about itself
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from gds_api.autonomy.learning_bridge import (  # noqa: E402
    YIELD_EVIDENCE_SOURCE,
    is_actionable,
    learn_from_evidence,
    records_from_evidence,
)
from gds_api.autonomy.outcome import MAX_DELTA  # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
    else:
        FAILED.append(f"{name}: {detail}")


def evidence(rows, verdict="supported"):
    return {"comparisons": rows, "verdict": verdict}


def row(target, score, findings):
    return {"target": target, "predicted_score": score, "findings_created": findings}


# ---------------------------------------------------------------------------
# POSITIVE — a supported verdict with enough engagements moves a weight
# ---------------------------------------------------------------------------

good = evidence([
    row("api.globaldigitalsecurity.io", 90, 4),
    row("api.globaldigitalsecurity.io", 85, 3),
    row("api.globaldigitalsecurity.io", 80, 2),
    row("api.globaldigitalsecurity.io", 70, 1),
    row("api.globaldigitalsecurity.io", 60, 1),
])

records = records_from_evidence(good)
check("positive: one record per comparison", len(records) == 5, str(len(records)))
check("positive: grouped by host", all(r.choice == "target-class:api.globaldigitalsecurity.io" for r in records),
      repr({r.choice for r in records}))
check("positive: a productive engagement is a success", all(r.measured_success for r in records))

report = learn_from_evidence(good, weights={"target-class:api.globaldigitalsecurity.io": 0.5})
check("positive: the bridge learns", report["learned"] is True, report["reason"])
check("positive: the weight moves upward", report["weights"]["target-class:api.globaldigitalsecurity.io"] > 0.5,
      str(report["weights"]))
check("positive: the move is bounded", report["deltas"]["target-class:api.globaldigitalsecurity.io"] <= MAX_DELTA,
      str(report["deltas"]))
check("positive: the decision is recorded", report["decision"] is not None)

# an unproductive but highly-scored target must move downward
poor = evidence([row("quiet.example.com", 95, 0)] * 5)
report_poor = learn_from_evidence(poor, weights={"target-class:quiet.example.com": 0.5})
check("positive: a high score with no yield moves downward",
      report_poor["weights"]["target-class:quiet.example.com"] < 0.5,
      str(report_poor["weights"]))


# ---------------------------------------------------------------------------
# SEAM — the predicted score is never evidence about itself
# ---------------------------------------------------------------------------

check("seam: every record cites the findings table as evidence",
      all(r.evidence_source == YIELD_EVIDENCE_SOURCE for r in records),
      repr({r.evidence_source for r in records}))
check("seam: the source is not the score", YIELD_EVIDENCE_SOURCE != "predicted_score")
check("seam: the score is carried only for comparison",
      records[0].predicted_score == 90, str(records[0].predicted_score))
check("seam: evidence_ref names the measured yield",
      "findings_created" in records[0].evidence_ref, records[0].evidence_ref)

# a maximum score with zero yield must be a FAILURE, not a success
contradicted = records_from_evidence(evidence([row("x.example.com", 100, 0)]))
check("seam: a perfect score with no yield is a measured failure",
      contradicted[0].measured_success is False, str(contradicted[0].measured_success))


# ---------------------------------------------------------------------------
# NEGATIVE — respect the upstream gate
# ---------------------------------------------------------------------------

for verdict in ("not_yet_measurable", "inconclusive", "weird_unknown"):
    ok, reason = is_actionable(evidence([row("a.example.com", 90, 3)] * 5, verdict=verdict))
    check(f"negative: {verdict} is not actionable", ok is False, reason)
    rep = learn_from_evidence(evidence([row("a.example.com", 90, 3)] * 5, verdict=verdict),
                              weights={"target-class:a.example.com": 0.5})
    check(f"negative: {verdict} learns nothing", rep["learned"] is False, rep["reason"])
    check(f"negative: {verdict} leaves weights untouched",
          rep["weights"] == {"target-class:a.example.com": 0.5}, str(rep["weights"]))
    check(f"negative: {verdict} explains why", bool(rep["reason"]))

ok_supported, _ = is_actionable(evidence([], verdict="supported"))
check("negative: supported is actionable", ok_supported is True)


# ---------------------------------------------------------------------------
# MISSING MEASUREMENT IS NOT ZERO
# ---------------------------------------------------------------------------

partial = evidence([
    row("a.example.com", 90, 3),
    {"target": "a.example.com", "predicted_score": 80},   # no yield recorded
])
partial_records = records_from_evidence(partial)
check("missing yield is skipped, not counted as failure", len(partial_records) == 1,
      str(len(partial_records)))

malformed = evidence([
    {"target": "a.example.com", "predicted_score": 90, "findings_created": "many"},
    "not a dict",
    row("a.example.com", 90, 2),
])
check("malformed rows are skipped, not crashed on", len(records_from_evidence(malformed)) == 1,
      str(len(records_from_evidence(malformed))))

check("empty evidence learns nothing",
      learn_from_evidence(evidence([], verdict="supported"), weights={})["learned"] is False)


# ---------------------------------------------------------------------------
# BOUNDS AND NON-MUTATION
# ---------------------------------------------------------------------------

big = evidence([row("hot.example.com", 99, 10)] * 40)
report_big = learn_from_evidence(big, weights={"target-class:hot.example.com": 0.9})
check("bounds: a long perfect record cannot exceed the cap",
      report_big["weights"]["target-class:hot.example.com"] <= 1.0,
      str(report_big["weights"]))

original = {"target-class:api.globaldigitalsecurity.io": 0.5}
learn_from_evidence(good, weights=original)
check("non-mutation: the input weight map is untouched", original == {"target-class:api.globaldigitalsecurity.io": 0.5},
      str(original))

# thin evidence is refused by the judge even when the verdict is actionable
thin = evidence([row("new.example.com", 90, 2)])
report_thin = learn_from_evidence(thin, weights={"target-class:new.example.com": 0.5})
check("thin evidence: one engagement does not move a weight",
      report_thin["learned"] is False, report_thin["reason"])
check("thin evidence: the refusal is explained",
      report_thin["decision"] is not None, "no decision recorded")


# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------

print(f"\nA4 bridge acceptance: {len(PASSED)} passed, {len(FAILED)} failed\n")
for name in PASSED:
    print(f"  PASS  {name}")
for name in FAILED:
    print(f"  FAIL  {name}")

if FAILED:
    print()
    sys.exit(1)
print("\nA4 bridge verified — evidence reaches the judge, and the score cannot testify about itself.\n")
