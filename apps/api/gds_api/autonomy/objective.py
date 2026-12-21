"""A2 — Self-chosen objective.

A1 decides WHEN to act. A2 decides WHAT to investigate.

The difference that matters: A1's mission goal is written by a human in a registry.
A2's objective is proposed by the model from measured state, inside an authorised
scope, with a stated hypothesis and the evidence that prompted it.

THE SAFETY SHAPE, and it is the whole point of this module:

    the MODEL proposes.
    the RULE decides whether the proposal may run.

Nothing here trusts model output. A proposal is structurally validated, its target
is checked against the same authorisation gate the pentest layer uses
(status active, authorised_from <= now <= authorised_until, host match), and it is
refused BEFORE dispatch rather than after. There is no override flag and no test mode.

The M4 rule-based executor is untouched. A2 chooses the question; it does not gain
new powers to answer it.

Pure functions only in this file, so both halves of the proof run without a model,
a database or a network:

    POSITIVE  a proposal naming an asset and a hypothesis is accepted
    NEGATIVE  an out-of-scope target is refused before anything runs
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# Targets are compared case-insensitively and without a scheme or trailing slash.
_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9\-_.]*[a-z0-9])?$")


@dataclass(frozen=True)
class ScopeEntry:
    """One authorised target, as the gate reads it."""

    host: str
    status: str
    authorized_from: datetime
    authorized_until: datetime


@dataclass(frozen=True)
class Objective:
    """What the agent has decided to investigate, and why."""

    question: str
    hypothesis: str
    target: str
    target_type: str
    rationale: str
    evidence_refs: tuple[str, ...]
    proposed_agents: tuple[str, ...]
    confidence: float = 0.0

    def as_record(self) -> dict:
        return {
            "question": self.question,
            "hypothesis": self.hypothesis,
            "target": self.target,
            "target_type": self.target_type,
            "rationale": self.rationale,
            "evidence_refs": list(self.evidence_refs),
            "proposed_agents": list(self.proposed_agents),
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class ScopeDecision:
    allowed: bool
    reason: str
    matched_host: str | None = None

    def as_record(self) -> dict:
        return {"allowed": self.allowed, "reason": self.reason, "matched_host": self.matched_host}


def normalise_host(value: str) -> str:
    """Lower-case, strip scheme, path and port. Deterministic, no cleverness."""
    v = (value or "").strip().lower()
    for prefix in ("https://", "http://"):
        if v.startswith(prefix):
            v = v[len(prefix):]
    v = v.split("/", 1)[0]
    # strip a port only when it is a plain :digits suffix
    if ":" in v:
        head, _, tail = v.rpartition(":")
        if tail.isdigit():
            v = head
    return v.strip(".")


class ProposalRejected(ValueError):
    """A model proposal that cannot be trusted enough to act on."""


REQUIRED_FIELDS = ("question", "hypothesis", "target", "rationale")


def parse_proposal(raw: Any) -> Objective:
    """Turn untrusted model output into an Objective, or refuse it.

    Deliberately strict. A proposal with no evidence is not a proposal, it is a
    guess, and a guess that starts an investigation on a real host is exactly what
    this platform must not do.
    """
    if not isinstance(raw, dict):
        raise ProposalRejected(f"proposal must be an object, got {type(raw).__name__}")

    missing = [f for f in REQUIRED_FIELDS if not str(raw.get(f) or "").strip()]
    if missing:
        raise ProposalRejected(f"proposal is missing required fields: {missing}")

    evidence = raw.get("evidence_refs") or []
    if not isinstance(evidence, (list, tuple)) or not evidence:
        raise ProposalRejected(
            "proposal carries no evidence_refs; an objective must name what prompted it"
        )

    agents = raw.get("proposed_agents") or []
    if not isinstance(agents, (list, tuple)) or not agents:
        raise ProposalRejected("proposal names no agents to carry it out")

    target = normalise_host(str(raw["target"]))
    if not _HOST_RE.match(target):
        raise ProposalRejected(f"target {raw['target']!r} is not a plain host or IP")

    try:
        confidence = float(raw.get("confidence", 0.0))
    except (TypeError, ValueError):
        raise ProposalRejected("confidence must be numeric") from None
    if not 0.0 <= confidence <= 1.0:
        raise ProposalRejected(f"confidence {confidence} is outside 0..1")

    return Objective(
        question=str(raw["question"]).strip(),
        hypothesis=str(raw["hypothesis"]).strip(),
        target=target,
        target_type=str(raw.get("target_type") or "host").strip(),
        rationale=str(raw["rationale"]).strip(),
        evidence_refs=tuple(str(e) for e in evidence),
        proposed_agents=tuple(str(a) for a in agents),
        confidence=confidence,
    )


def check_scope(
    objective: Objective,
    scope: list[ScopeEntry],
    now: datetime | None = None,
) -> ScopeDecision:
    """Decide whether this objective may proceed. Refuses BEFORE dispatch.

    Same rules as the pentest authorisation gate, applied to a proposed objective:
      - an entry must exist whose host matches
      - that entry must be ACTIVE
      - now must fall inside authorised_from .. authorised_until

    A wildcard, a prefix match or a "close enough" host is not accepted. If the
    target is not named, it is not authorised.
    """
    now = now or datetime.now(timezone.utc)
    target = normalise_host(objective.target)

    if not target:
        return ScopeDecision(False, "objective names no target")

    matches = [e for e in scope if normalise_host(e.host) == target]
    if not matches:
        return ScopeDecision(
            False,
            f"target {target!r} is not in the authorised scope; refused before dispatch",
        )

    reasons: list[str] = []
    for entry in matches:
        if str(entry.status).lower() != "active":
            reasons.append(f"{target} authorisation status is {entry.status!r}, not 'active'")
            continue
        if now < entry.authorized_from:
            reasons.append(f"{target} authorisation is not yet valid (starts {entry.authorized_from.isoformat()})")
            continue
        if now > entry.authorized_until:
            reasons.append(f"{target} authorisation expired at {entry.authorized_until.isoformat()}")
            continue
        return ScopeDecision(
            True,
            f"{target} is authorised until {entry.authorized_until.isoformat()}",
            matched_host=target,
        )

    return ScopeDecision(False, "; ".join(reasons) or f"no usable authorisation for {target}")


def gate(raw_proposal: Any, scope: list[ScopeEntry], now: datetime | None = None) -> tuple[Objective | None, ScopeDecision]:
    """The full gate: validate the proposal, then check its target.

    Returns (objective, decision). The objective is returned even when refused, so
    the refusal can be recorded with what was proposed and why it was denied.
    """
    try:
        objective = parse_proposal(raw_proposal)
    except ProposalRejected as exc:
        return None, ScopeDecision(False, f"proposal rejected: {exc}")

    decision = check_scope(objective, scope, now=now)
    return objective, decision
