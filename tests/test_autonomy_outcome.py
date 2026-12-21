#!/usr/bin/env python3
"""A4 acceptance tests — outcome learning.

Runs with no database, no model and no host:

    python3 tests/test_autonomy_outcome.py

The A4 proof has three parts:
  POSITIVE  consistent independent evidence moves a weight, in the right direction
  NEGATIVE  self-referential evidence is refused — this is the M5 trap
  NEGATIVE  thin evidence is refused, and every adjustment is bounded
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from gds_api.autonomy.outcome import (  # noqa: E402
    MAX_DELTA,
    MIN_SAMPLES,
    NEUTRAL_PRIOR,
    OutcomeRecord,
    apply_deltas,
    judge,
)

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
    else:
        FAILED.append(f"{name}: {detail}")


def rec(choice: str, success: bool, source: str = "findings_table", i: int = 0) -> OutcomeRecord:
    return OutcomeRecord(
        decision_id=f"d-{choice}-{i}",
        choice=choice,
        predicted_score=0.8,
        measured_success=success,
        evidence_source=source,
        evidence_ref=f"findings:{i}",
    )


# ---------------------------------------------------------------------------
# POSITIVE — independent evidence moves a weight in the right direction
# ---------------------------------------------------------------------------

# 5 successes of 6 grounded outcomes on a real finding status change
good = [rec("target-class:web", True, i=i) for i in range(5)] + [rec("target-class:web", False, i=5)]
d_good = judge(good)

check("positive: choice is permitted", len(d_good.deltas()) == 1, repr(d_good.as_record()))
delta = d_good.deltas().get("target-class:web", 0.0)
check("positive: weight moves upward on a high success rate", delta > 0, str(delta))
check("positive: delta stays within the cap", abs(delta) <= MAX_DELTA, str(delta))
check("positive: reason cites the sample count", "grounded sample" in d_good.judgements[0].reason,
      d_good.judgements[0].reason)
check("positive: success rate is recorded",
      abs(d_good.judgements[0].success_rate - (5 / 6)) < 1e-9,
      str(d_good.judgements[0].success_rate))

# poor results move it the other way
poor = [rec("target-class:legacy", False, i=i) for i in range(5)] + [rec("target-class:legacy", True, i=5)]
d_poor = judge(poor)
check("positive: weight moves downward on a low success rate",
      d_poor.deltas().get("target-class:legacy", 0.0) < 0,
      str(d_poor.deltas()))


# ---------------------------------------------------------------------------
# NEGATIVE — THE M5 TRAP: a ranking may not learn from its own ranking
# ---------------------------------------------------------------------------

self_referential = [rec("target-class:web", True, source="ranking", i=i) for i in range(6)]
d_self = judge(self_referential)

check("M5 trap: self-referential evidence moves nothing", d_self.deltas() == {}, repr(d_self.deltas()))
check("M5 trap: the refusal is recorded, not dropped", len(d_self.refused) == 1, str(len(d_self.refused)))
check("M5 trap: refusal names the offending source", "ranking" in d_self.refused[0].reason,
      d_self.refused[0].reason)
check("M5 trap: refusal states the principle",
      "its own output" in d_self.refused[0].reason, d_self.refused[0].reason)

for bad_source in ("predicted_score", "self_report", "model_claim", "scheduler", "score"):
    d = judge([rec("c", True, source=bad_source, i=i) for i in range(6)])
    check(f"M5 trap: {bad_source} refused", d.deltas() == {}, repr(d.deltas()))

# ONE tainted record poisons an otherwise clean choice
mixed = [rec("target-class:web", True, i=i) for i in range(6)]
mixed.append(rec("target-class:web", True, source="ranking", i=99))
d_mixed = judge(mixed)
check("M5 trap: one tainted record poisons the whole choice", d_mixed.deltas() == {}, repr(d_mixed.deltas()))
check("M5 trap: the poison is explained", "non-independent" in d_mixed.refused[0].reason,
      d_mixed.refused[0].reason)


# ---------------------------------------------------------------------------
# NEGATIVE — thin evidence is not evidence
# ---------------------------------------------------------------------------

thin = [rec("target-class:new", True, i=i) for i in range(MIN_SAMPLES - 1)]
d_thin = judge(thin)
check("thin evidence: below the minimum is refused", d_thin.deltas() == {}, repr(d_thin.deltas()))
check("thin evidence: refusal states the minimum", str(MIN_SAMPLES) in d_thin.refused[0].reason,
      d_thin.refused[0].reason)

exact = [rec("target-class:edge", True, i=i) for i in range(MIN_SAMPLES)]
d_exact = judge(exact)
check("thin evidence: exactly the minimum is permitted", len(d_exact.deltas()) == 1, repr(d_exact.deltas()))

# measured exactly at the prior teaches nothing
neutral = [rec("target-class:flat", i % 2 == 0, i=i) for i in range(6)]
d_neutral = judge(neutral)
check("neutral result moves nothing", d_neutral.deltas() == {}, repr(d_neutral.deltas()))


# ---------------------------------------------------------------------------
# BOUNDS — no single judgement can run away
# ---------------------------------------------------------------------------

unanimous = [rec("target-class:perfect", True, i=i) for i in range(50)]
d_max = judge(unanimous)
check("bounds: a perfect record cannot exceed the cap",
      abs(d_max.deltas()["target-class:perfect"]) <= MAX_DELTA,
      str(d_max.deltas()))

catastrophic = [rec("target-class:broken", False, i=i) for i in range(50)]
d_min = judge(catastrophic)
check("bounds: a total failure cannot exceed the cap downward",
      abs(d_min.deltas()["target-class:broken"]) <= MAX_DELTA,
      str(d_min.deltas()))


# ---------------------------------------------------------------------------
# APPLYING — bounded, non-mutating, ceiling respected
# ---------------------------------------------------------------------------

weights = {"target-class:perfect": 0.95}
applied = apply_deltas(weights, d_max)
check("apply: ceiling is respected", applied["target-class:perfect"] <= 1.0,
      str(applied["target-class:perfect"]))
check("apply: original map is not mutated", weights["target-class:perfect"] == 0.95,
      str(weights["target-class:perfect"]))
check("apply: refused choices are untouched",
      apply_deltas({"x": 0.5}, d_self) == {"x": 0.5},
      repr(apply_deltas({"x": 0.5}, d_self)))
check("apply: unknown choice defaults to the prior",
      abs(apply_deltas({}, d_exact)["target-class:edge"] - (NEUTRAL_PRIOR + d_exact.deltas()["target-class:edge"])) < 1e-9,
      repr(apply_deltas({}, d_exact)))


# ---------------------------------------------------------------------------
# DETERMINISM AND MIXED EVIDENCE
# ---------------------------------------------------------------------------

batch = (
    [rec("a", True, i=i) for i in range(6)]
    + [rec("b", False, i=i) for i in range(6)]
    + [rec("c", True, source="ranking", i=i) for i in range(6)]
)
r1 = judge(batch).as_record()
r2 = judge(batch).as_record()
check("determinism: identical evidence gives identical judgement", r1 == r2)

d_batch = judge(batch)
check("mixed: only the grounded choices move", set(d_batch.deltas()) == {"a", "b"},
      repr(sorted(d_batch.deltas())))
check("mixed: the tainted choice is refused", any(j.choice == "c" for j in d_batch.refused),
      repr([j.choice for j in d_batch.refused]))
check("mixed: output order is stable", [j.choice for j in d_batch.judgements] == ["a", "b"],
      repr([j.choice for j in d_batch.judgements]))


# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------

print(f"\nA4 acceptance: {len(PASSED)} passed, {len(FAILED)} failed\n")
for name in PASSED:
    print(f"  PASS  {name}")
for name in FAILED:
    print(f"  FAIL  {name}")

if FAILED:
    print()
    sys.exit(1)
print("\nA4 outcome learning verified — including the M5 self-reference guard.\n")
