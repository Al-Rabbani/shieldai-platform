#!/usr/bin/env python3
"""A4 store and ranking-hook acceptance tests.

Runs with no database and no host:

    python3 tests/test_autonomy_target_adjustments.py

Proves three things:
  SAFE      an absent or corrupt store yields 0, so a fresh install ranks exactly as today
  BOUNDED   a learned adjustment can never outvote the findings that are actually open
  INERT     the live ranking still passes nothing, so the "yield is never scored" invariant holds
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from gds_api.autonomy.target_adjustments import (  # noqa: E402
    MAX_ADJUSTMENT,
    adjustment_for,
    delta_to_points,
    load_adjustments,
    save_adjustments,
)
from gds_api.pentest.target_selection import SEVERITY_WEIGHT, score_target  # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
    else:
        FAILED.append(f"{name}: {detail}")


tmpdir = Path(tempfile.mkdtemp())
store = str(tmpdir / "target_adjustments.json")


# ---------------------------------------------------------------------------
# SAFE — absence and corruption both degrade to zero
# ---------------------------------------------------------------------------

check("absent store returns 0", adjustment_for("api.example.com", path=store) == 0)
check("absent store loads as empty", load_adjustments(path=store) == {})

Path(store).write_text("{ this is not json")
check("corrupt store returns 0", adjustment_for("api.example.com", path=store) == 0)
check("corrupt store loads as empty", load_adjustments(path=store) == {})

Path(store).write_text(json.dumps(["not", "a", "dict"]))
check("wrong-shaped store returns 0", adjustment_for("api.example.com", path=store) == 0)

Path(store).write_text(json.dumps({"a.example.com": {"adjustment": "huge"}}))
check("non-numeric adjustment is skipped", adjustment_for("a.example.com", path=store) == 0)


# ---------------------------------------------------------------------------
# BOUNDED — the adjustment can never outvote the findings
# ---------------------------------------------------------------------------

check("the cap equals the internet-facing bonus", MAX_ADJUSTMENT == 10, str(MAX_ADJUSTMENT))
check("the cap is below one critical finding",
      MAX_ADJUSTMENT < SEVERITY_WEIGHT["critical"],
      f"{MAX_ADJUSTMENT} vs {SEVERITY_WEIGHT['critical']}")
check("the cap is below one high finding",
      MAX_ADJUSTMENT < SEVERITY_WEIGHT["high"], f"{MAX_ADJUSTMENT} vs {SEVERITY_WEIGHT['high']}")

check("delta_to_points maps a positive delta", delta_to_points(0.05) == 5, str(delta_to_points(0.05)))
check("delta_to_points maps a negative delta", delta_to_points(-0.05) == -5, str(delta_to_points(-0.05)))
check("delta_to_points clamps upward", delta_to_points(0.15) == MAX_ADJUSTMENT, str(delta_to_points(0.15)))
check("delta_to_points clamps downward", delta_to_points(-0.15) == -MAX_ADJUSTMENT, str(delta_to_points(-0.15)))
check("delta_to_points survives garbage", delta_to_points("nonsense") == 0)
check("delta_to_points zero stays zero", delta_to_points(0.0) == 0)


# ---------------------------------------------------------------------------
# PERSISTENCE — bounded on write and on read
# ---------------------------------------------------------------------------

save_adjustments({"target-class:api.example.com": 0.05}, basis="6 grounded samples", path=store)
check("save persists the adjustment", adjustment_for("api.example.com", path=store) == 5,
      str(adjustment_for("api.example.com", path=store)))
check("save records the basis",
      load_adjustments(path=store)["api.example.com"]["basis"] == "6 grounded samples",
      repr(load_adjustments(path=store)))

# a hand-edited oversized value is clamped on read
Path(store).write_text(json.dumps({"evil.example.com": {"adjustment": 9999}}))
check("an oversized stored value is clamped on read",
      adjustment_for("evil.example.com", path=store) == MAX_ADJUSTMENT,
      str(adjustment_for("evil.example.com", path=store)))

save_adjustments({"target-class:HTTPS://API.Example.com/path": -0.05}, basis="test", path=store)
check("hosts are normalised on write", adjustment_for("api.example.com", path=store) == -5,
      str(adjustment_for("api.example.com", path=store)))


# ---------------------------------------------------------------------------
# INERT — the live ranking is unchanged
# ---------------------------------------------------------------------------

base = dict(criticals=1, highs=2, mediums=0, lows=0,
            last_engagement_hours=100.0, internet_facing=True)

score_default, reasons_default = score_target(**base)
score_zero, reasons_zero = score_target(**base, learned_adjustment=0)

check("default score is unchanged by the new parameter", score_default == score_zero,
      f"{score_default} vs {score_zero}")
check("default reasons are unchanged", reasons_default == reasons_zero,
      f"{reasons_default} vs {reasons_zero}")
check("no adjustment reason appears by default",
      not any("learned adjustment" in r for r in reasons_default), repr(reasons_default))

score_adj, reasons_adj = score_target(**base, learned_adjustment=5)
check("a supplied adjustment is applied", score_adj == score_default + 5,
      f"{score_adj} vs {score_default}")
check("a supplied adjustment is explained",
      any("learned adjustment" in r for r in reasons_adj), repr(reasons_adj))
check("the explanation says it is advisory",
      any("advisory" in r for r in reasons_adj), repr(reasons_adj))

# the safety property, stated as behaviour: one critical finding outweighs any learned bonus
crit_only, _ = score_target(criticals=1, highs=0, mediums=0, lows=0,
                            last_engagement_hours=1.0, internet_facing=False)
best_possible_learned, _ = score_target(criticals=0, highs=0, mediums=0, lows=0,
                                        last_engagement_hours=1.0, internet_facing=False,
                                        learned_adjustment=MAX_ADJUSTMENT)
check("a full learned bonus cannot outrank a single critical finding",
      crit_only > best_possible_learned, f"{crit_only} vs {best_possible_learned}")


# ---------------------------------------------------------------------------
# INVARIANT — rank() still passes nothing, so yield is still never scored
# ---------------------------------------------------------------------------

source = (ROOT / "apps" / "api" / "gds_api" / "pentest" / "target_selection.py").read_text()
rank_call = source[source.index("score, reasons = score_target("):]
rank_call = rank_call[:rank_call.index(")") + 1]
check("rank() does not pass a learned adjustment", "learned_adjustment" not in rank_call, rank_call)
check("the yield-is-never-scored invariant is still stated",
      "YIELD IS REPORTED, NEVER SCORED" in source)


# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------

print(f"\nA4 store acceptance: {len(PASSED)} passed, {len(FAILED)} failed\n")
for name in PASSED:
    print(f"  PASS  {name}")
for name in FAILED:
    print(f"  FAIL  {name}")

if FAILED:
    print()
    sys.exit(1)
print("\nA4 store verified — fail-safe, bounded, and inert in the live ranking.\n")
