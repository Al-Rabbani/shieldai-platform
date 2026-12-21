"""A1 — Self-initiation.

The platform starts work because a MEASURED CONDITION tripped, not because a
cron entry came due and not because a human asked.

Design rule, and the reason this module is testable without a database:

    the DECISION is a pure function over measured state.
    the only parts that touch the world are collect_measured_state() and dispatch(),
    and they live in self_initiation.py.

So `evaluate()` can be read, unit-tested and reasoned about with no PostgreSQL,
no network and no running platform. Same inputs always produce the same triggers.

No randomness anywhere. No simulation. A condition either measured true or it did
not, and the observation that caused every decision is recorded verbatim.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Comparators are an explicit table, never eval(), so a condition definition
# cannot execute code. Adding one is a deliberate edit to this dict.
COMPARATORS = {
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<=": lambda a, b: a <= b,
    "<": lambda a, b: a < b,
}

VALID_SEVERITIES = ("critical", "high", "medium", "low", "info")


@dataclass(frozen=True)
class Condition:
    """A declared threshold over measured state.

    cooldown_seconds is what stops the loop becoming noise. A condition that stays
    true does not re-fire on every pass; it re-fires only when the cooldown has
    elapsed, so one incident produces one mission rather than one per minute.
    """

    condition_id: str
    description: str
    field: str
    comparator: str
    threshold: Any
    severity: str
    goal: str
    agents: tuple[str, ...]
    cooldown_seconds: int
    context: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.comparator not in COMPARATORS:
            raise ValueError(
                f"{self.condition_id}: unknown comparator {self.comparator!r}. "
                f"Allowed: {sorted(COMPARATORS)}"
            )
        if self.severity not in VALID_SEVERITIES:
            raise ValueError(
                f"{self.condition_id}: unknown severity {self.severity!r}. "
                f"Allowed: {list(VALID_SEVERITIES)}"
            )
        if self.cooldown_seconds < 0:
            raise ValueError(f"{self.condition_id}: cooldown_seconds must be >= 0")

    def holds(self, measured: dict[str, Any]) -> bool:
        """True when the condition is measurable AND met.

        A field that is absent is NOT treated as zero. If we cannot measure it we
        do not claim it tripped, because inventing a value is the one thing this
        platform must never do.
        """
        if self.field not in measured:
            return False
        value = measured[self.field]
        if value is None:
            return False
        return COMPARATORS[self.comparator](value, self.threshold)


@dataclass(frozen=True)
class Trigger:
    """One decision to act, with the observation that caused it."""

    condition_id: str
    severity: str
    field: str
    observed_value: Any
    comparator: str
    threshold: Any
    observation: str
    goal: str
    agents: tuple[str, ...]
    context: dict
    decided_at: float

    def as_record(self) -> dict:
        """The audit record. Names what was seen, where, and against what bound."""
        return {
            "condition_id": self.condition_id,
            "severity": self.severity,
            "field": self.field,
            "observed_value": self.observed_value,
            "comparator": self.comparator,
            "threshold": self.threshold,
            "observation": self.observation,
            "goal": self.goal,
            "agents": list(self.agents),
            "context": self.context,
            "decided_at": self.decided_at,
        }


def _describe(cond: Condition, value: Any) -> str:
    """A sentence a human can audit without reading code."""
    return (
        f"{cond.field} measured {value!r}, "
        f"threshold {cond.comparator} {cond.threshold!r}"
    )


def evaluate(
    measured: dict[str, Any],
    conditions: list[Condition],
    fired: dict[str, float] | None = None,
    now: float = 0.0,
) -> list[Trigger]:
    """Decide which conditions warrant starting work.

    Pure function. `fired` maps condition_id -> unix ts of the last time it fired,
    and `now` is injected rather than read from the clock so tests are deterministic.

    Returns triggers in the order the conditions were declared, so output is stable.
    """
    fired = fired or {}
    triggers: list[Trigger] = []

    for cond in conditions:
        if not cond.holds(measured):
            continue
        last = fired.get(cond.condition_id)
        if last is not None and (now - last) < cond.cooldown_seconds:
            # Still true, but already acted on recently. Acting again would be noise.
            continue
        value = measured[cond.field]
        triggers.append(
            Trigger(
                condition_id=cond.condition_id,
                severity=cond.severity,
                field=cond.field,
                observed_value=value,
                comparator=cond.comparator,
                threshold=cond.threshold,
                observation=_describe(cond, value),
                goal=cond.goal,
                agents=cond.agents,
                context=dict(cond.context),
                decided_at=now,
            )
        )

    return triggers


# ---------------------------------------------------------------------------
# The declared conditions.
#
# Every field below is measurable from tables that exist in the restored
# database, and every field name is exactly what collect_measured_state() emits.
#
# DELIBERATELY NOT DECLARED YET, because their state source is not confirmed:
#   - sla-breached: sla_due_at / sla_breached exist in the BASE schema only and
#     are absent from every migration, so the owning table cannot be named from
#     the repository. Declaring it now would ship a condition that can never fire.
#   - risk-score-drop: there is no global risk-score history table in the
#     migrations, so a delta cannot be computed without inventing one.
# A condition that cannot be measured is not a condition. Both go in when their
# source is confirmed on the host, not before.
# ---------------------------------------------------------------------------

DEFAULT_CONDITIONS: list[Condition] = [
    Condition(
        condition_id="critical-finding-appeared",
        description="An open critical finding exists on the platform.",
        field="open_critical",
        comparator=">=",
        threshold=1,
        severity="critical",
        goal=(
            "An open CRITICAL finding has been measured on the platform. Identify the affected "
            "asset, confirm the finding against the evidence store, determine exploitability, "
            "and report whether it is reachable from the internet."
        ),
        agents=("ai-vuln-director", "ai-threat-hunter"),
        cooldown_seconds=3600,
        context={"scope": "gds-platform", "trigger": "critical-finding-appeared"},
    ),
    Condition(
        condition_id="kev-unpatched",
        description="An open finding matches a CISA KEV entry.",
        field="kev_open",
        comparator=">=",
        threshold=1,
        severity="high",
        goal=(
            "An open finding matches the CISA KEV catalogue. Confirm the KEV match, identify "
            "the fixed version, and state whether a patch is available."
        ),
        agents=("ai-vuln-director",),
        cooldown_seconds=21600,
        context={"scope": "gds-platform", "trigger": "kev-unpatched"},
    ),
    Condition(
        condition_id="scanner-silence",
        description="A scanner is past its scheduled run and is not paused.",
        field="silent_scanners",
        comparator=">=",
        threshold=1,
        severity="medium",
        goal=(
            "One or more scanners are past their scheduled run. Identify which, how overdue "
            "they are, and whether the cause is the schedule, a capability refusal or a failure."
        ),
        agents=("ai-soc-director",),
        cooldown_seconds=43200,
        context={"scope": "gds-platform", "trigger": "scanner-silence"},
    ),
]
