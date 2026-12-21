"""A3 wiring — the delegation pass inside a running mission.

`execute_mission` runs its agents, then aggregates. There is no step between, so an
agent that discovers it cannot finish its own objective has no way to ask another
agent for help. This module is that step.

TWO DESIGN CHOICES THAT MATTER, both learned from bugs already made in this layer:

1. DELEGATION IS DRIVEN BY STRUCTURED INTENT, NOT BY READING PROSE.
   An agent result may carry a `delegation_intent` with explicit fields:
       {"needs_capability": "nuclei", "task": "...", "why": "..."}
   Nothing here infers a delegation from a summary sentence. A3 already shipped one
   bug where substring-matching "not reachable" read as reachable; inferring intent
   from prose would be the same mistake with a bigger blast radius.

   Consequence, stated plainly: if no agent emits a delegation_intent, this pass does
   nothing. That is the honest current state. Teaching the reasoning loop to emit
   intents is a separate change, and until it lands this pass is correct but idle.

2. THE DELEGATE IS RESOLVED FROM CAPABILITIES, DETERMINISTICALLY.
   Given "needs nuclei", the candidate agents are those holding it, excluding the
   requester, sorted by id. First match wins. No model chooses the delegate, so the
   same intent always resolves to the same agent.

Every refusal is returned with its reason so the mission report can show what was
asked for and declined, rather than silently doing nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .delegation import (
    MAX_DELEGATION_DEPTH,
    DelegationDecision,
    DelegationLedger,
    DelegationRequest,
    DelegationResult,
    check_delegation,
)


@dataclass(frozen=True)
class DelegationPlan:
    """What the pass intends to do, before anything runs."""

    requests: tuple[DelegationRequest, ...] = ()
    refusals: tuple[tuple[DelegationRequest, DelegationDecision], ...] = ()
    ignored: tuple[tuple[str, str], ...] = ()   # (agent_id, reason) for unusable intents

    def as_record(self) -> dict:
        return {
            "permitted": [
                {"from": r.from_agent, "to": r.to_agent, "task": r.task,
                 "requires_capability": r.requires_capability}
                for r in self.requests
            ],
            "refused": [
                {"from": r.from_agent, "to": r.to_agent, "reason": d.reason}
                for r, d in self.refusals
            ],
            "ignored": [{"agent": a, "reason": why} for a, why in self.ignored],
        }


def agents_holding(capabilities: dict[str, set[str]], capability: str) -> list[str]:
    """Every agent that holds a capability, sorted so resolution is deterministic."""
    return sorted(a for a, caps in capabilities.items() if capability in caps)


def _intent_of(result: Any) -> dict | None:
    """Pull a structured delegation intent out of an agent result, if present."""
    if not isinstance(result, dict):
        return None
    intent = result.get("delegation_intent")
    return intent if isinstance(intent, dict) else None


def plan_delegations(
    agent_results: list[Any],
    capabilities: dict[str, set[str]],
    chain: tuple[str, ...] = (),
    correlation_id: str = "",
    max_depth: int = MAX_DELEGATION_DEPTH,
) -> DelegationPlan:
    """Turn structured intents into gated delegation requests. Pure.

    A request that fails the A3 gate is returned in `refusals` with its reason. An
    intent that cannot be turned into a request at all (no capability named, no agent
    holds it) is returned in `ignored`, also with a reason. Nothing is dropped
    silently and nothing runs here.
    """
    requests: list[DelegationRequest] = []
    refusals: list[tuple[DelegationRequest, DelegationDecision]] = []
    ignored: list[tuple[str, str]] = []

    for result in agent_results:
        intent = _intent_of(result)
        if intent is None:
            continue

        from_agent = str(result.get("agent_id") or "").strip()
        capability = str(intent.get("needs_capability") or "").strip()
        task = str(intent.get("task") or "").strip()
        why = str(intent.get("why") or "").strip()

        if not from_agent:
            ignored.append(("?", "delegation intent on a result with no agent_id"))
            continue
        if not capability:
            ignored.append((from_agent, "delegation intent names no needs_capability"))
            continue

        candidates = [a for a in agents_holding(capabilities, capability) if a != from_agent]
        if not candidates:
            ignored.append((
                from_agent,
                f"no other agent holds {capability!r}; the intent cannot be satisfied",
            ))
            continue

        request = DelegationRequest(
            from_agent=from_agent,
            to_agent=candidates[0],
            task=task,
            why=why,
            requires_capability=capability,
            chain=chain,
            correlation_id=correlation_id,
        )
        decision = check_delegation(request, capabilities, max_depth=max_depth)
        if decision.allowed:
            requests.append(request)
        else:
            refusals.append((request, decision))

    return DelegationPlan(
        requests=tuple(requests),
        refusals=tuple(refusals),
        ignored=tuple(ignored),
    )


async def run_delegation_pass(
    plan: DelegationPlan,
    execute: Callable[[str, str, dict], Any],
    context: dict | None = None,
) -> tuple[list[DelegationResult], dict]:
    """Carry out the permitted delegations, one at a time, recording every outcome.

    `execute` is injected so this is testable without the real reasoning bridge. It is
    awaited with (agent_id, task, context) and must return an object or dict carrying
    `success`, `summary`, and optionally `verdict` and `tool_calls`.

    A delegate that fails is recorded as a failed DelegationResult, not raised: one
    agent's failure must not abandon the mission.
    """
    context = context or {}
    ledger = DelegationLedger()
    results: list[DelegationResult] = []

    for request in plan.requests:
        decision = DelegationDecision(True, "permitted by plan", request.depth())
        ledger.record(request, decision)
        try:
            outcome = await execute(request.to_agent, request.task, dict(context))
        except Exception as exc:  # noqa: BLE001 - a delegate crash must not kill the mission
            result = DelegationResult(
                request=request,
                succeeded=False,
                verdict="inconclusive",
                summary=f"delegate raised {type(exc).__name__}: {exc}",
            )
            results.append(result)
            ledger.record_result(result)
            continue

        def _get(key: str, default: Any = None) -> Any:
            if isinstance(outcome, dict):
                return outcome.get(key, default)
            return getattr(outcome, key, default)

        verdict = str(_get("verdict") or "inconclusive")
        if verdict not in ("confirmed", "refuted", "inconclusive"):
            verdict = "inconclusive"

        tool_calls = _get("tool_calls") or []
        result = DelegationResult(
            request=request,
            succeeded=bool(_get("success")),
            verdict=verdict,
            summary=str(_get("summary") or "")[:2000],
            evidence_refs=tuple(_get("evidence_refs") or ()),
            tool_calls=len(tool_calls) if isinstance(tool_calls, list) else 0,
        )
        results.append(result)
        ledger.record_result(result)

    for request, decision in plan.refusals:
        ledger.record(request, decision)

    return results, ledger.as_dict() if hasattr(ledger, "as_dict") else {
        "entries": ledger.entries,
        "delegations": ledger.delegations(),
        "refusals": ledger.refusals(),
    }
