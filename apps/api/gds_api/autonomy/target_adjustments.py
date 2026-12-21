"""A4 — the learned per-target adjustment store.

A4's judge produces a delta per target class. M5's ranking scores a target from
its actual findings, plus a fixed internet-facing bonus and a staleness bonus.
Those are different granularities, so the join is not "change the severity
weights". It is: a bounded per-target adjustment added on top of the evidence.

WHY IT IS BOUNDED, and this is the safety property:

    MAX_ADJUSTMENT equals INTERNET_FACING_BONUS.

A learned prior may nudge the ranking. It may never outvote the findings that are
actually open on the target. One critical finding is worth 40; no amount of
historical yield can add more than 10. Learning adjusts, it does not decide.

WHY IT IS FAIL-SAFE:

    a missing, unreadable or corrupt store returns 0.

So an install with no learning pass behaves EXACTLY as the ranking does today.
Nothing here can make the ranking worse by being absent, and a damaged file
degrades to current behaviour rather than to a crash.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

STORE_PATH = "/opt/gds-os/target_adjustments.json"

# Equal to INTERNET_FACING_BONUS in pentest/target_selection.py, on purpose.
MAX_ADJUSTMENT = 10

# A judge delta is in [-0.15, 0.15]; scale it to score points, then clamp.
_DELTA_TO_POINTS = 100


def _normalise(host: str) -> str:
    value = (host or "").strip().lower()
    for prefix in ("https://", "http://"):
        if value.startswith(prefix):
            value = value[len(prefix):]
    value = value.split("/", 1)[0]
    if ":" in value:
        head, _, tail = value.rpartition(":")
        if tail.isdigit():
            value = head
    return value


def delta_to_points(delta: float) -> int:
    """Map a judge delta onto a bounded score adjustment."""
    try:
        points = int(round(float(delta) * _DELTA_TO_POINTS))
    except (TypeError, ValueError):
        return 0
    return max(-MAX_ADJUSTMENT, min(MAX_ADJUSTMENT, points))


def load_adjustments(path: str = STORE_PATH) -> dict:
    """Read the store. Anything wrong with it yields an empty map, never an error."""
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    clean: dict = {}
    for host, entry in data.items():
        if not isinstance(entry, dict):
            continue
        try:
            value = int(entry.get("adjustment", 0))
        except (TypeError, ValueError):
            continue
        clean[_normalise(host)] = {
            "adjustment": max(-MAX_ADJUSTMENT, min(MAX_ADJUSTMENT, value)),
            "learned_at": entry.get("learned_at"),
            "basis": entry.get("basis"),
        }
    return clean


def adjustment_for(host: str, path: str = STORE_PATH) -> int:
    """The learned adjustment for one host, or 0. Never raises."""
    entry = load_adjustments(path).get(_normalise(host))
    return int(entry["adjustment"]) if entry else 0


def save_adjustments(deltas: dict[str, float], basis: str, path: str = STORE_PATH) -> dict:
    """Persist learned adjustments from judge deltas. Bounded, and atomic.

    Writes via a temp file and os.replace so a reader never sees a half-written
    store, and a crash mid-write cannot leave the ranking reading garbage.
    """
    current = load_adjustments(path)
    now = datetime.now(timezone.utc).isoformat()

    for choice, delta in deltas.items():
        host = choice.split(":", 1)[1] if ":" in choice else choice
        host = _normalise(host)
        if not host:
            continue
        current[host] = {
            "adjustment": delta_to_points(delta),
            "learned_at": now,
            "basis": basis,
        }

    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(current, f, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return current
