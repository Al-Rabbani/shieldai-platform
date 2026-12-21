"""The posture-drop alert: a pure decision, so it can be tested without a database.

The rule the settings card promises is simple to state and easy to get wrong:

    alert when the score is below the threshold, or when it fell by at least max_drop_points since the
    previous reading.

Three things this refuses to do, each of which would look like a working alert:

  * fire on the FIRST reading. A drop needs two readings. With one snapshot the honest answer is
    'insufficient_history', not 'quiet' - 'quiet' claims the score was measured and fine.
  * treat a missing config as disabled. No config means nobody has set a threshold, so the verdict says
    'not_configured' and the caller can say so out loud instead of reporting a calm system.
  * compare readings from different scorers. A score computed under a different scoring policy is a
    different quantity; a "drop" across that boundary is a change of ruler, not a change of posture.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Closed set. A caller that matches on prose is how "not reachable" got read as "reachable" before.
VERDICTS = ("disabled", "not_configured", "insufficient_history", "scorer_changed", "below_threshold",
            "dropped", "quiet")


@dataclass(frozen=True)
class AlertDecision:
    verdict: str
    reason: str
    score: float | None = None
    previous_score: float | None = None
    drop: float | None = None
    threshold: float | None = None
    max_drop: float | None = None
    severity: str | None = None
    detail: dict = field(default_factory=dict)

    @property
    def should_alert(self) -> bool:
        return self.verdict in ("below_threshold", "dropped")


def evaluate_posture_alert(
    config: dict | None,
    current: dict | None,
    previous: dict | None,
) -> AlertDecision:
    """Decide whether the newest posture reading warrants an alert.

    `current` and `previous` are snapshot rows (or dicts) carrying at least overall_score; `previous` is the
    reading immediately before `current`. Nothing here writes or sends.
    """
    if not config:
        return AlertDecision(
            verdict="not_configured",
            reason="No posture alert configuration exists for this tenant, so no threshold has been set.",
        )
    if config.get("is_enabled") is False:
        return AlertDecision(
            verdict="disabled",
            reason="The posture alert is switched off in settings.",
            threshold=_num(config.get("threshold_score")),
            max_drop=_num(config.get("max_drop_points")),
        )

    threshold = _num(config.get("threshold_score"))
    max_drop = _num(config.get("max_drop_points"))
    if current is None:
        return AlertDecision(
            verdict="insufficient_history",
            reason="No posture reading has been captured yet, so there is nothing to compare.",
            threshold=threshold, max_drop=max_drop,
        )

    score = _num(current.get("overall_score"))
    if score is None:
        return AlertDecision(
            verdict="insufficient_history",
            reason="The newest posture reading carries no score.",
            threshold=threshold, max_drop=max_drop,
        )

    if previous is None:
        # Deliberately not 'quiet': one reading cannot show a fall, and a first run that reported calm would
        # be reporting a comparison nobody made.
        return AlertDecision(
            verdict="insufficient_history",
            reason="Only one posture reading exists; a drop needs a previous reading to compare against.",
            score=score, threshold=threshold, max_drop=max_drop,
            detail={"readings": 1},
        )

    if (current.get("scorer") or "") != (previous.get("scorer") or ""):
        return AlertDecision(
            verdict="scorer_changed",
            reason=(
                f"The two readings were produced by different scorers ({previous.get('scorer')!r} then "
                f"{current.get('scorer')!r}), so the difference is a change of scoring policy, not of posture."
            ),
            score=score, previous_score=_num(previous.get("overall_score")),
            threshold=threshold, max_drop=max_drop,
        )

    previous_score = _num(previous.get("overall_score"))
    drop = round(previous_score - score, 1) if previous_score is not None else None

    if threshold is not None and score < threshold:
        return AlertDecision(
            verdict="below_threshold",
            reason=f"Posture score {score} is below the configured threshold of {threshold}.",
            score=score, previous_score=previous_score, drop=drop,
            threshold=threshold, max_drop=max_drop, severity="high",
            detail={"condition": "below_threshold"},
        )
    if drop is not None and max_drop is not None and drop >= max_drop:
        return AlertDecision(
            verdict="dropped",
            reason=f"Posture score fell {drop} points since the previous reading (limit {max_drop}).",
            score=score, previous_score=previous_score, drop=drop,
            threshold=threshold, max_drop=max_drop, severity="high",
            detail={"condition": "dropped"},
        )

    return AlertDecision(
        verdict="quiet",
        reason=(
            f"Posture score {score} is at or above the threshold of {threshold} and moved "
            f"{'+' if (drop or 0) < 0 else ''}{-(drop or 0):g} points since the previous reading."
        ),
        score=score, previous_score=previous_score, drop=drop,
        threshold=threshold, max_drop=max_drop,
    )


def _num(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
