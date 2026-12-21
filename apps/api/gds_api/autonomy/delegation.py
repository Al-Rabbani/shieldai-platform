"""A3 — Team formation.

A2 lets one agent choose an objective. A3 lets an agent hand part of that objective
to another agent mid-mission, await the answer, and act differently because of it.

What already exists in this platform and is NOT rebuilt here:
  - shared mission memory: mission_orchestrator._store_shared_finding / _get_shared_findings
  - a Redis pub/sub message bus: agentic/message_bus.py, with a handoff stub
  - parallel execution: execute_mission() via asyncio.gather

What does not exist, and is the whole of A3:
  - a GOVERNED delegation: depth-bounded, cycle-free, capability-checked
  - proof that a delegate's result actually changes the delegator's next decision

THE SAFETY SHAPE, same discipline as A2:

    the agent proposes a delegation.
    the rule decides whether it may happen.

Delegation is where autonomy usually runs away: an agent asks another agent, which
asks a third, and nobody can say afterwards who authorised what. So the bounds are
structural, not advisory:

  - no self-delegation
  - no cycles: if B is already in the chain, B cannot be asked again
  - a hard depth cap
  - the delegate must actually hold the capability the task needs
  - every refusal is recorded with its reason, never dropped silently

Pure functions only, so both halves of the A3 proof run with no Redis, no model
and no database.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_DELEGATION_DEPTH = 3


@dataclass(frozen=True)
class DelegationRequest:
    """One agent asking another to do part of the work."""

    from_agent: str
    to_agent: str
    task: str
    why: str
    requires_capability: str
    chain: tuple[str, ...] = ()
    correlation_id: str = ""

    def depth(self) -> int:
        """How many hops have already happened. The chain includes the originator."""
        return max(len(self.chain) - 1, 0)


@dataclass(frozen=True)
class DelegationDecision:
    allowed: bool
    reason: str
    depth: int

    def as_record(self) -> dict:
        return {"allowed": self.allowed, "reason": self.reason, "depth": self.depth}


VALID_VERDICTS = ("confirmed", "refuted", "inconclusive")


@dataclass(frozen=True)
class DelegationResult:
    """What came back. Provenance travels with the answer, always.

    `verdict` is a closed set on purpose. A delegator must never decide by
    substring-matching prose, because "not reachable" contains "reachable" and a
    decision built on that reads a refutation as a confirmation. The delegate states
    a verdict; the prose is for humans.
    """

    request: DelegationRequest
    succeeded: bool
    summary: str
    verdict: str = "inconclusive"
    evidence_refs: tuple[str, ...] = ()
    tool_calls: int = 0

    def __post_init__(self):
        if self.verdict not in VALID_VERDICTS:
            raise ValueError(
                f"verdict {self.verdict!r} is not one of {list(VALID_VERDICTS)}"
            )

    def as_record(self) -> dict:
        return {
            "from_agent": self.request.from_agent,
            "to_agent": self.request.to_agent,
            "task": self.request.task,
            "requires_capability": self.request.requires_capability,
            "chain": list(self.request.chain),
            "correlation_id": self.request.correlation_id,
            "succeeded": self.succeeded,
            "verdict": self.verdict,
            "summary": self.summary,
            "evidence_refs": list(self.evidence_refs),
            "tool_calls": self.tool_calls,
        }


class DelegationRefused(ValueError):
    """A delegation that the rules will not permit."""


def check_delegation(
    request: DelegationRequest,
    capabilities: dict[str, set[str]],
    max_depth: int = MAX_DELEGATION_DEPTH,
) -> DelegationDecision:
    """Decide whether this delegation may happen.

    `capabilities` maps agent_id -> the set of capabilities that agent holds.
    A capability name must be present for the delegate or the delegation is refused,
    because handing work to an agent that cannot do it produces a confident failure.
    """
    depth = request.depth()

    if not request.from_agent or not request.to_agent:
        return DelegationDecision(False, "delegation names no from_agent or to_agent", depth)

    if request.from_agent == request.to_agent:
        return DelegationDecision(
            False, f"{request.from_agent} cannot delegate to itself", depth
        )

    if not request.task.strip():
        return DelegationDecision(False, "delegation carries no task", depth)

    if not request.why.strip():
        return DelegationDecision(False, "delegation states no reason", depth)

    if depth >= max_depth:
        return DelegationDecision(
            False,
            f"delegation depth {depth} would exceed the cap of {max_depth}",
            depth,
        )

    chain = tuple(request.chain) + (request.from_agent,)
    if request.to_agent in chain:
        return DelegationDecision(
            False,
            f"cycle refused: {request.to_agent} already appears in the chain {list(chain)}",
            depth,
        )

    if request.to_agent not in capabilities:
        return DelegationDecision(
            False, f"unknown agent {request.to_agent!r}; it holds no registered capabilities", depth
        )

    if request.requires_capability not in capabilities[request.to_agent]:
        return DelegationDecision(
            False,
            f"{request.to_agent} does not hold capability "
            f"{request.requires_capability!r}; it holds {sorted(capabilities[request.to_agent])}",
            depth,
        )

    return DelegationDecision(
        True,
        f"{request.to_agent} holds {request.requires_capability!r} at depth {depth}",
        depth,
    )


@dataclass
class DelegationLedger:
    """Every delegation and every refusal, in order, with provenance.

    A refusal is as important to keep as a success: it is the record that the
    platform declined to act and why.
    """

    entries: list[dict] = field(default_factory=list)

    def record(self, request: DelegationRequest, decision: DelegationDecision) -> None:
        self.entries.append({
            "from_agent": request.from_agent,
            "to_agent": request.to_agent,
            "task": request.task,
            "requires_capability": request.requires_capability,
            "chain": list(request.chain),
            "correlation_id": request.correlation_id,
            "allowed": decision.allowed,
            "reason": decision.reason,
            "depth": decision.depth,
        })

    def record_result(self, result: DelegationResult) -> None:
        self.entries.append({"result": result.as_record()})

    def refusals(self) -> list[dict]:
        return [e for e in self.entries if e.get("allowed") is False]

    def delegations(self) -> list[dict]:
        return [e for e in self.entries if e.get("allowed") is True]

    def next_chain(self, request: DelegationRequest) -> tuple[str, ...]:
        """The chain to carry into any further delegation, without duplicates.

        The delegator is usually already the last entry, so appending it blindly
        inflates the chain and makes the depth cap fire early.
        """
        chain = list(request.chain)
        for agent in (request.from_agent, request.to_agent):
            if agent not in chain:
                chain.append(agent)
        return tuple(chain)


def apply_result(state: dict[str, Any], result: DelegationResult) -> dict[str, Any]:
    """Fold a delegate's answer into the delegator's state.

    Returns a NEW dict. The point of A3 is that this changes what the delegator
    does next, so the state carries the finding and the provenance together.
    """
    updated = dict(state)
    findings = list(updated.get("delegated_findings", []))
    findings.append({
        "from": result.request.to_agent,
        "succeeded": result.succeeded,
        "verdict": result.verdict,
        "summary": result.summary,
        "evidence_refs": list(result.evidence_refs),
        "correlation_id": result.request.correlation_id,
    })
    updated["delegated_findings"] = findings
    updated["last_delegation_succeeded"] = result.succeeded
    return updated
