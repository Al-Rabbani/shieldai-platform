"""A4 bridge — from the pentest ranking's evidence to a bounded weight change.

This is the piece that was missing. `pentest/target_selection.py:weights_evidence()`
already answers "has the ranking been right?" and returns a verdict. Nothing consumed
that verdict, so the answer changed no future decision. A4's `judge()` can act on
evidence, but only on `OutcomeRecord`s. This module is the join between them.

THE ONE THING THAT MATTERS HERE, and it is the M5 trap at the integration boundary:

    the predicted_score is what the ranking CLAIMED.
    findings_created is what the platform MEASURED.

So every record this bridge emits carries `evidence_source="findings_table"`, because
the yield was read from real findings rows. The score is carried as `predicted_score`
for comparison only and is never admissible as evidence about itself. If this bridge
ever set evidence_source from the score, A4 would be learning from the ranking's own
opinion and the M5 guard would be defeated at the seam rather than in the judge.

It also respects the upstream gate. `weights_evidence` refuses to offer a verdict
before 3 engagements across 2 hosts; when it says `not_yet_measurable`, this bridge
emits nothing rather than treating silence as evidence.

Pure functions. No database, no model, no host.
"""

from __future__ import annotations

from typing import Any

from .outcome import LearningDecision, OutcomeRecord, apply_deltas, judge

# The yield was measured from findings rows, which are independent of the score
# that predicted them. This constant is the whole safety argument of the bridge.
YIELD_EVIDENCE_SOURCE = "findings_table"

# Verdicts from weights_evidence that carry enough basis to learn from.
ACTIONABLE_VERDICTS = frozenset({"supported", "contradicted"})


def _host_of(target: str | None) -> str:
    """Group engagements by host, so a weight is learned per target, not globally."""
    value = (target or "").strip().lower()
    for prefix in ("https://", "http://"):
        if value.startswith(prefix):
            value = value[len(prefix):]
    value = value.split("/", 1)[0]
    if ":" in value:
        head, _, tail = value.rpartition(":")
        if tail.isdigit():
            value = head
    return value or "unknown"


def records_from_evidence(evidence: dict[str, Any]) -> list[OutcomeRecord]:
    """Turn a `weights_evidence` payload into measured outcome records.

    Every record's evidence is the observed yield, never the predicted score.
    Engagements that produced no comparison are skipped rather than counted as
    failures, because a missing measurement is not a zero.
    """
    comparisons = evidence.get("comparisons") or []
    records: list[OutcomeRecord] = []

    for index, row in enumerate(comparisons):
        if not isinstance(row, dict):
            continue
        if "findings_created" not in row:
            continue

        try:
            findings = int(row["findings_created"])
            predicted = float(row.get("predicted_score") or 0)
        except (TypeError, ValueError):
            continue

        target = _host_of(row.get("target"))
        records.append(OutcomeRecord(
            decision_id=f"engagement:{target}:{index}",
            choice=f"target-class:{target}",
            predicted_score=predicted,
            measured_success=findings > 0,
            evidence_source=YIELD_EVIDENCE_SOURCE,
            evidence_ref=f"findings_created={findings} for {target}",
        ))

    return records


def is_actionable(evidence: dict[str, Any]) -> tuple[bool, str]:
    """Should A4 learn from this evidence at all?

    Defers to the upstream gate rather than second-guessing it. A ranking with no
    basis yet must not have its weights moved on the strength of one engagement.
    """
    verdict = str(evidence.get("verdict") or "").strip().lower()

    if verdict == "not_yet_measurable":
        return False, (
            "weights_evidence reports not_yet_measurable; learning before there is a basis "
            "would move a weight on nothing"
        )
    if verdict == "inconclusive":
        return False, "weights_evidence reports inconclusive; no direction to learn in"
    if verdict not in ACTIONABLE_VERDICTS:
        return False, f"unrecognised verdict {verdict!r}; refusing to learn from it"
    return True, f"verdict {verdict!r} carries a basis"


def learn_from_evidence(
    evidence: dict[str, Any],
    weights: dict[str, float],
    min_samples: int | None = None,
    max_delta: float | None = None,
) -> dict[str, Any]:
    """The whole A4 path: evidence -> records -> judge -> bounded weights.

    Returns a report carrying the decision, the new weights, and — importantly —
    the reason nothing moved when nothing moved.
    """
    actionable, basis = is_actionable(evidence)
    if not actionable:
        return {
            "learned": False,
            "reason": basis,
            "weights": dict(weights),
            "decision": None,
        }

    records = records_from_evidence(evidence)
    if not records:
        return {
            "learned": False,
            "reason": "no comparable engagements in the evidence payload",
            "weights": dict(weights),
            "decision": None,
        }

    kwargs: dict[str, Any] = {}
    if min_samples is not None:
        kwargs["min_samples"] = min_samples
    if max_delta is not None:
        kwargs["max_delta"] = max_delta
    decision: LearningDecision = judge(records, **kwargs)

    deltas = decision.deltas()
    if not deltas:
        return {
            "learned": False,
            "reason": "the judge permitted no adjustment",
            "weights": dict(weights),
            "decision": decision.as_record(),
        }

    return {
        "learned": True,
        "reason": basis,
        "weights": apply_deltas(weights, decision),
        "deltas": deltas,
        "decision": decision.as_record(),
    }
