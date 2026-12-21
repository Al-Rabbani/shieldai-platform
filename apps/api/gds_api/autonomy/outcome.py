"""A4 — Outcome learning.

A3 lets agents work together. A4 lets the platform change its future decisions
because past results were MEASURED.

The trap this module exists to avoid, stated by the platform itself. From
pentest/engagement_scheduler.py:

    "it does not calibrate the M5 weights. Feeding a ranking's own outcomes back
     into the ranking makes it agree with itself, so the yield is RECORDED here
     (findings per engagement, against the score that predicted them) and left for
     `weights_evidence` to judge. The scheduler's job is to produce the evidence,
     not to be persuaded by it."

A4 IS that judge. So the one thing it must never do is learn from its own output.

THE RULE, and it is the whole design:

    an adjustment is only permitted when the outcome was measured against evidence
    that is INDEPENDENT of the decision that produced it.

A ranking that learns from its own ranking converges on self-agreement, not on
truth. So every outcome record must name where its measurement came from, and a
record whose evidence came from the predicting subsystem is REFUSED, not
down-weighted, not flagged, refused.

Three further bounds, because learning on thin evidence is worse than not learning:

  - a minimum sample size per choice
  - a hard cap on how far one judgement may move a weight
  - an explicit refusal reason for every choice that does not move

Pure functions only, so both halves of the A4 proof run with no database, no model
and no host:

    POSITIVE  consistent independent evidence moves a weight, in the right direction
    NEGATIVE  self-referential evidence is refused, and so is thin evidence
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Evidence that is INDEPENDENT of the decision being judged. A measurement is only
# admissible if it came from one of these.
INDEPENDENT_EVIDENCE = frozenset({
    "findings_table",      # a finding row actually changed status
    "rescan",              # a fresh scan contradicted or confirmed the claim
    "human_review",        # a person confirmed the outcome
    "delegation_verdict",  # a delegate returned a structured verdict
    "sla_deadline",        # measured against a stored deadline, not a prediction
})

# Sources that are the decision talking about itself. Never admissible.
SELF_REFERENTIAL_EVIDENCE = frozenset({
    "ranking",
    "predicted_score",
    "self_report",
    "model_claim",
    "scheduler",
    "score",
})

MIN_SAMPLES = 5
MAX_DELTA = 0.15
NEUTRAL_PRIOR = 0.5


@dataclass(frozen=True)
class OutcomeRecord:
    """One measured result, with the provenance of its measurement."""

    decision_id: str
    choice: str
    predicted_score: float
    measured_success: bool
    evidence_source: str
    evidence_ref: str

    def is_grounded(self) -> bool:
        """True only when the evidence is independent of the prediction."""
        source = (self.evidence_source or "").strip().lower()
        if source in SELF_REFERENTIAL_EVIDENCE:
            return False
        return source in INDEPENDENT_EVIDENCE


@dataclass(frozen=True)
class ChoiceJudgement:
    """What was decided about one choice, and why."""

    choice: str
    allowed: bool
    reason: str
    samples: int
    grounded_samples: int
    success_rate: float | None
    delta: float

    def as_record(self) -> dict:
        return {
            "choice": self.choice,
            "allowed": self.allowed,
            "reason": self.reason,
            "samples": self.samples,
            "grounded_samples": self.grounded_samples,
            "success_rate": self.success_rate,
            "delta": self.delta,
        }


@dataclass(frozen=True)
class LearningDecision:
    judgements: tuple[ChoiceJudgement, ...] = ()
    refused: tuple[ChoiceJudgement, ...] = ()

    def deltas(self) -> dict[str, float]:
        """Only the permitted adjustments, ready to apply to a weight."""
        return {j.choice: j.delta for j in self.judgements if j.allowed}

    def as_record(self) -> dict:
        return {
            "applied": [j.as_record() for j in self.judgements],
            "refused": [j.as_record() for j in self.refused],
        }


def _clamp(value: float, bound: float) -> float:
    return max(-bound, min(bound, value))


def judge(
    records: list[OutcomeRecord],
    min_samples: int = MIN_SAMPLES,
    max_delta: float = MAX_DELTA,
) -> LearningDecision:
    """Decide which weights may move, and by how much.

    Deterministic: the same records always produce the same decision. Choices are
    processed in sorted order so the output is stable and diffable.
    """
    by_choice: dict[str, list[OutcomeRecord]] = {}
    for record in records:
        by_choice.setdefault(record.choice, []).append(record)

    applied: list[ChoiceJudgement] = []
    refused: list[ChoiceJudgement] = []

    for choice in sorted(by_choice):
        group = by_choice[choice]
        total = len(group)
        grounded = [r for r in group if r.is_grounded()]

        # A self-referential record poisons the whole choice. If any part of the
        # evidence for a choice is the decision judging itself, we do not average
        # it with clean evidence and hope. We refuse the choice.
        tainted = [r for r in group if not r.is_grounded()]
        if tainted:
            sources = sorted({r.evidence_source for r in tainted})
            refused.append(ChoiceJudgement(
                choice=choice,
                allowed=False,
                reason=(
                    f"refused: evidence for {choice!r} includes non-independent source(s) "
                    f"{sources}; a decision cannot learn from its own output"
                ),
                samples=total,
                grounded_samples=len(grounded),
                success_rate=None,
                delta=0.0,
            ))
            continue

        if len(grounded) < min_samples:
            refused.append(ChoiceJudgement(
                choice=choice,
                allowed=False,
                reason=(
                    f"refused: {len(grounded)} grounded sample(s) for {choice!r}, "
                    f"minimum is {min_samples}"
                ),
                samples=total,
                grounded_samples=len(grounded),
                success_rate=None,
                delta=0.0,
            ))
            continue

        rate = sum(1 for r in grounded if r.measured_success) / len(grounded)
        raw = rate - NEUTRAL_PRIOR
        delta = _clamp(raw, max_delta)

        if delta == 0.0:
            refused.append(ChoiceJudgement(
                choice=choice,
                allowed=False,
                reason=f"refused: {choice!r} measured exactly at the neutral prior; nothing to learn",
                samples=total,
                grounded_samples=len(grounded),
                success_rate=rate,
                delta=0.0,
            ))
            continue

        applied.append(ChoiceJudgement(
            choice=choice,
            allowed=True,
            reason=(
                f"{len(grounded)} grounded sample(s) at a {rate:.0%} success rate; "
                f"weight moves by {delta:+.3f} (cap {max_delta:.3f})"
            ),
            samples=total,
            grounded_samples=len(grounded),
            success_rate=rate,
            delta=delta,
        ))

    return LearningDecision(judgements=tuple(applied), refused=tuple(refused))


def apply_deltas(weights: dict[str, float], decision: LearningDecision,
                 floor: float = 0.0, ceiling: float = 1.0) -> dict[str, float]:
    """Return a NEW weight map with the permitted deltas applied and bounded.

    Never mutates the input, so a rejected learning pass cannot leave a half-applied
    state behind.
    """
    updated = dict(weights)
    for choice, delta in decision.deltas().items():
        current = float(updated.get(choice, NEUTRAL_PRIOR))
        updated[choice] = max(floor, min(ceiling, current + delta))
    return updated
