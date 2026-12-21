#!/usr/bin/env python3
"""A1 acceptance tests for the self-initiation decision logic.

Runs with no database, no network and no platform:

    python3 tests/test_autonomy_conditions.py

Both halves of the A1 proof are here:
  POSITIVE  a breached threshold produces exactly one trigger, naming the observation
  NEGATIVE  a clean measurement produces nothing

The negative half matters as much as the positive one. A loop that fires when
nothing is wrong is not autonomy, it is noise.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from gds_api.autonomy import (  # noqa: E402
    Condition,
    DEFAULT_CONDITIONS,
    evaluate,
)

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
    else:
        FAILED.append(f"{name}: {detail}")


# ---------------------------------------------------------------------------
# POSITIVE — a real breach must start exactly one mission
# ---------------------------------------------------------------------------

clean = {
    "open_critical": 0,
    "kev_open": 0,
    "silent_scanners": 0,
}

breached = dict(clean, open_critical=3)

t = evaluate(breached, DEFAULT_CONDITIONS, fired={}, now=1_000_000.0)

check("positive: one trigger for one breached condition", len(t) == 1, f"got {len(t)}")
if t:
    trig = t[0]
    check("positive: correct condition", trig.condition_id == "critical-finding-appeared", trig.condition_id)
    check("positive: observed value recorded", trig.observed_value == 3, repr(trig.observed_value))
    check("positive: threshold recorded", trig.threshold == 1, repr(trig.threshold))
    check(
        "positive: observation names field, value and bound",
        "open_critical" in trig.observation and "3" in trig.observation and "1" in trig.observation,
        trig.observation,
    )
    check("positive: severity carried", trig.severity == "critical", trig.severity)
    check("positive: agents carried", trig.agents == ("ai-vuln-director", "ai-threat-hunter"), repr(trig.agents))
    rec = trig.as_record()
    check(
        "positive: audit record is complete",
        set(rec) >= {
            "condition_id", "severity", "field", "observed_value",
            "comparator", "threshold", "observation", "goal", "agents", "context", "decided_at",
        },
        repr(sorted(rec)),
    )

# ---------------------------------------------------------------------------
# NEGATIVE — a clean measurement must start nothing
# ---------------------------------------------------------------------------

t_clean = evaluate(clean, DEFAULT_CONDITIONS, fired={}, now=1_000_000.0)
check("negative: clean state produces no triggers", t_clean == [], f"got {t_clean}")

# ---------------------------------------------------------------------------
# UNMEASURABLE IS NOT ZERO
# ---------------------------------------------------------------------------

t_missing = evaluate({}, DEFAULT_CONDITIONS, fired={}, now=1_000_000.0)
check("missing field is not treated as a breach", t_missing == [], f"got {t_missing}")

t_none = evaluate(dict(clean, open_critical=None), DEFAULT_CONDITIONS, fired={}, now=1_000_000.0)
check("null measurement is not treated as a breach", t_none == [], f"got {t_none}")

# ---------------------------------------------------------------------------
# COOLDOWN — one incident, one mission
# ---------------------------------------------------------------------------

first = evaluate(breached, DEFAULT_CONDITIONS, fired={}, now=1_000_000.0)
check("cooldown: first pass fires", len(first) == 1, f"got {len(first)}")

fired = {"critical-finding-appeared": 1_000_000.0}
second = evaluate(breached, DEFAULT_CONDITIONS, fired=fired, now=1_000_000.0 + 60)
check("cooldown: does not re-fire 60s later", second == [], f"got {second}")

third = evaluate(breached, DEFAULT_CONDITIONS, fired=fired, now=1_000_000.0 + 3601)
check("cooldown: re-fires after the cooldown elapses", len(third) == 1, f"got {len(third)}")

# ---------------------------------------------------------------------------
# EVERY DECLARED CONDITION ACTUALLY FIRES ON ITS OWN BREACH
# ---------------------------------------------------------------------------

for cond in DEFAULT_CONDITIONS:
    measured = dict(clean)
    # push the condition's own field past its threshold
    if cond.comparator == "<=":
        measured[cond.field] = cond.threshold - 1
    elif cond.comparator == ">=":
        measured[cond.field] = cond.threshold + 1
    elif cond.comparator == ">":
        measured[cond.field] = cond.threshold + 1
    elif cond.comparator == "<":
        measured[cond.field] = cond.threshold - 1
    else:
        measured[cond.field] = cond.threshold

    fired_ids = [x.condition_id for x in evaluate(measured, DEFAULT_CONDITIONS, fired={}, now=0.0)]
    check(f"wiring: {cond.condition_id} fires on its own breach", cond.condition_id in fired_ids, repr(fired_ids))

# ---------------------------------------------------------------------------
# DETERMINISM AND ORDER
# ---------------------------------------------------------------------------

many = dict(clean, open_critical=2, kev_open=5, silent_scanners=2)
a = [x.condition_id for x in evaluate(many, DEFAULT_CONDITIONS, fired={}, now=5.0)]
b = [x.condition_id for x in evaluate(many, DEFAULT_CONDITIONS, fired={}, now=5.0)]
check("determinism: identical inputs give identical output", a == b, f"{a} vs {b}")
check("order: follows declaration order", a == [c.condition_id for c in DEFAULT_CONDITIONS], repr(a))
check("every declared condition fires when all are breached", len(a) == len(DEFAULT_CONDITIONS), repr(a))

# ---------------------------------------------------------------------------
# REJECTS MALFORMED CONDITIONS AT CONSTRUCTION, NOT AT RUNTIME
# ---------------------------------------------------------------------------

try:
    Condition("x", "d", "f", "__import__", 1, "high", "g", (), 0)
    check("rejects unknown comparator", False, "no error raised")
except ValueError:
    check("rejects unknown comparator", True)

try:
    Condition("x", "d", "f", ">=", 1, "catastrophic", "g", (), 0)
    check("rejects unknown severity", False, "no error raised")
except ValueError:
    check("rejects unknown severity", True)

# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------

print(f"\nA1 acceptance: {len(PASSED)} passed, {len(FAILED)} failed\n")
for name in PASSED:
    print(f"  PASS  {name}")
for name in FAILED:
    print(f"  FAIL  {name}")

if FAILED:
    print()
    sys.exit(1)
print("\nA1 decision logic verified.\n")
