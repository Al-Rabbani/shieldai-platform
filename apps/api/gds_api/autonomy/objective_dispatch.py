"""A2 — from a model proposal to a dispatch, as a pure decision.

A2's own docstring states the shape: the MODEL proposes, the RULE decides. This
module is the rule half of the wiring, kept pure so it can be proved with no model,
no database and no network.

WHY A SEPARATE MODULE. run_self_initiation.py is the only part of A1/A2 that touches
PostgreSQL and HTTP. If the decision to dispatch lived there, it could only be tested
against a live host, and this platform's host is down. Here it is a function over
values: same proposal, same scope, same answer.

THE THREE OUTCOMES, and the difference between them matters:

  dispatch  a proposal passed the gate and names at least one agent this platform has.
            The mission goal is the model's objective, not the registry's static text.
  skip      the proposer proposed nothing, or the gate refused it, or no named agent
            exists. NOTHING runs. A refusal is a result and is recorded with its reason.
  fallback  A2 could not be consulted at all: no API key, provider error, no authorised
            scope to choose within, no candidate evidence. The caller may then run the
            A1 static goal it would have run before A2 existed.

WHY A GATE REFUSAL NEVER FALLS BACK. A refusal is a judgement that the proposed target
is not authorised. Falling back to a static goal on a refusal would mean the platform
answers "no" and then does something else anyway, which is exactly the behaviour the
scope gate exists to prevent. Only unavailability falls back, and it is recorded as
unavailability so the decision log shows which of the two happened.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping

from .objective import Objective, ScopeEntry, gate

DISPATCH = "dispatch"
SKIP = "skip"
FALLBACK = "fallback"

VALID_ACTIONS = (DISPATCH, SKIP, FALLBACK)


@dataclass(frozen=True)
class DispatchDecision:
    """What to do about one proposal, and why. Recorded verbatim in the decision log."""

    action: str
    reason: str
    goal: str = ""
    agents: tuple[str, ...] = ()
    objective: dict | None = None
    scope: dict | None = None

    def __post_init__(self):
        if self.action not in VALID_ACTIONS:
            raise ValueError(f"action {self.action!r} is not one of {list(VALID_ACTIONS)}")
        if self.action == DISPATCH and (not self.goal.strip() or not self.agents):
            raise ValueError("a dispatch needs a goal and at least one agent")

    def as_record(self) -> dict:
        return {
            "action": self.action,
            "reason": self.reason,
            "goal": self.goal,
            "agents": list(self.agents),
            "objective": self.objective,
            "scope": self.scope,
        }


def build_mission_goal(objective: Objective) -> str:
    """Render the objective as a mission goal a reasoning agent can act on.

    Everything the agent needs to disagree with the objective is in the text: the
    hypothesis is stated as falsifiable, and the evidence that prompted it is named,
    so a mission that refutes it can say so instead of confirming it.
    """
    evidence = ", ".join(objective.evidence_refs)
    return (
        "SELF-CHOSEN OBJECTIVE (A2). The platform selected this investigation from measured state; "
        "it was not written by a human for this run.\n\n"
        f"QUESTION: {objective.question}\n"
        f"HYPOTHESIS (falsifiable, and may turn out to be wrong): {objective.hypothesis}\n"
        f"TARGET: {objective.target} ({objective.target_type})\n"
        f"WHY THIS OUTRANKS THE OTHERS: {objective.rationale}\n"
        f"EVIDENCE THAT PROMPTED IT: {evidence}\n\n"
        "Investigate the target and state plainly whether the hypothesis held. If the evidence "
        "contradicts it, say so: a refuted hypothesis is a result, not a failure."
    )


def select_agents(objective: Objective, known_agents: Iterable[str]) -> tuple[tuple[str, ...], str]:
    """Keep the proposed agents that this platform actually has, in the proposal's order.

    A mission dispatched to an agent id that does not exist fails after the launch has
    already been recorded, so the filter happens before the dispatch, and an empty
    result is a refusal rather than a launch that cannot work.
    """
    known = {str(a) for a in (known_agents or ())}
    chosen: list[str] = []
    for agent in objective.proposed_agents:
        name = str(agent).strip()
        if name and name in known and name not in chosen:
            chosen.append(name)

    if not chosen:
        return (), (
            "none of the proposed agents exist on this platform "
            f"({list(objective.proposed_agents)}); refused before dispatch"
        )
    return tuple(chosen), ""


def decide(
    raw_proposal: Any,
    scope: list[ScopeEntry],
    known_agents: Iterable[str],
    now: datetime | None = None,
) -> DispatchDecision:
    """The whole rule: no_objective -> skip, gate -> skip, unknown agents -> skip, else dispatch."""
    if isinstance(raw_proposal, Mapping) and raw_proposal.get("no_objective"):
        reason = str(raw_proposal.get("reason") or "").strip() or "no reason given"
        return DispatchDecision(SKIP, f"no_objective: {reason}")

    objective, decision = gate(raw_proposal, scope, now=now)

    if objective is None:
        # Structurally invalid: not even an objective to record, only the refusal.
        return DispatchDecision(SKIP, decision.reason, scope=decision.as_record())

    record = objective.as_record()

    if not decision.allowed:
        return DispatchDecision(
            SKIP, decision.reason, objective=record, scope=decision.as_record()
        )

    agents, why = select_agents(objective, known_agents)
    if not agents:
        return DispatchDecision(SKIP, why, objective=record, scope=decision.as_record())

    return DispatchDecision(
        DISPATCH,
        f"{decision.reason}; agents {list(agents)}",
        goal=build_mission_goal(objective),
        agents=agents,
        objective=record,
        scope=decision.as_record(),
    )


def unavailable(reason: str, goal: str, agents: Iterable[str]) -> DispatchDecision:
    """A2 could not be consulted. The caller may run the A1 static goal instead.

    Deliberately a separate entry point from decide(): nothing the gate refuses can
    reach this path, because a refusal is not unavailability.
    """
    return DispatchDecision(
        FALLBACK,
        str(reason or "A2 unavailable"),
        goal=str(goal or ""),
        agents=tuple(str(a) for a in (agents or ())),
    )
