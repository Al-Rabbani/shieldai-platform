"""A4 — the learned prior is MEASURED against the live ranking, and never adopted by it.

A4 can measure whether previous engagements produced anything and persist a bounded per-target
adjustment. Whether that adjustment may move the live order is the owner's decision and it is still
open, so the honest thing to build is not the adoption: it is the measurement that answers the
question. shadow_rank() computes the order twice over the same candidates and reports the difference.

  POSITIVE   with no learned prior the two orders are identical
  POSITIVE   an adjustment large enough to change the top pick is reported as such
  SAFETY     the bound holds: one critical (40) still outvotes the maximum prior (10)
  SAFETY     the live ranking never reads the store, even when the store holds a value
  SAFETY     one ranking implementation, so the shadow cannot drift from the live order
  SAFETY     nothing that dispatches an engagement consumes the shadow

No database, no model, no network: these are functions over values.
"""

from __future__ import annotations

import inspect

from gds_api.autonomy import target_adjustments
from gds_api.pentest import target_selection
from gds_api.pentest.target_selection import rank, rank_with, shadow_rank

HOST_A = "api.globaldigitalsecurity.io"
HOST_B = "www.globaldigitalsecurity.io"


def entry(target, *, criticals=0, highs=0, mediums=0, lows=0, hours=0.0, internet=True,
          authorisations=1, engagements=0, produced=0, spent=0):
    return {
        "target": target,
        "target_type": "host",
        "criticals": criticals,
        "highs": highs,
        "mediums": mediums,
        "lows": lows,
        "last_engagement_hours": hours,
        "internet_facing": internet,
        "authorisations": authorisations,
        "engagements": engagements,
        "findings_produced": produced,
        "actions_spent": spent,
    }


def close_pair():
    """A ahead of B by 3 points: 12 + 10 = 22 against 9 + 10 = 19."""
    return [entry(HOST_A, highs=1), entry(HOST_B, mediums=3)]


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

def test_no_prior_means_the_two_orders_are_identical():
    report = shadow_rank(close_pair(), {})
    assert report["live_order"] == report["shadow_order"]
    assert report["top_would_change"] is False
    assert report["deltas"] == []


def test_a_prior_that_flips_the_top_pick_is_reported_as_a_flip():
    report = shadow_rank(close_pair(), {HOST_B: 10})

    assert report["live_order"] == [HOST_A, HOST_B]
    assert report["shadow_order"] == [HOST_B, HOST_A]
    assert report["top_would_change"] is True
    assert report["moved"] == [HOST_B, HOST_A]
    assert report["deltas"] == [
        {"target": HOST_B, "adjustment": 10, "live_score": 19, "shadow_score": 29},
    ], report["deltas"]


def test_a_target_with_no_prior_is_untouched():
    report = shadow_rank(close_pair(), {HOST_B: 4})
    touched = {row["target"] for row in report["deltas"]}
    assert touched == {HOST_B}


def test_the_report_states_that_it_changed_nothing():
    report = shadow_rank(close_pair(), {HOST_B: 10})
    assert "advisory only" in report["note"]
    assert "cannot reorder an engagement" in report["note"]


# ---------------------------------------------------------------------------
# SAFETY
# ---------------------------------------------------------------------------

def test_the_bound_holds_and_one_critical_still_outvotes_the_largest_prior():
    """MAX_ADJUSTMENT is 10 and a critical is 40: learning adjusts, it does not decide."""
    entries = [entry(HOST_A, criticals=1), entry(HOST_B, mediums=3)]
    report = shadow_rank(entries, {HOST_B: target_adjustments.MAX_ADJUSTMENT})

    assert target_adjustments.MAX_ADJUSTMENT == target_selection.INTERNET_FACING_BONUS
    assert report["shadow_order"] == [HOST_A, HOST_B], "the prior must not outvote a live critical"
    assert report["top_would_change"] is False
    assert report["deltas"][0]["shadow_score"] - report["deltas"][0]["live_score"] == 10


def test_the_live_ranking_never_reads_the_store(monkeypatch):
    """Even a store full of priors cannot move the live score, because rank() never asks for it."""
    monkeypatch.setattr(target_adjustments, "adjustment_for", lambda host, path=None: 10)
    monkeypatch.setattr(target_adjustments, "load_adjustments", lambda path=None: {HOST_B: 10})

    live, _ = rank(close_pair())
    assert [item["target"] for item in live] == [HOST_A, HOST_B]
    assert [item["score"] for item in live] == [22, 19]


def test_the_live_ranking_is_the_same_function_with_an_empty_map():
    source = inspect.getsource(target_selection.rank)
    code = [line.strip() for line in source.splitlines()
            if line.strip() and not line.strip().startswith("#")]
    assert code[-1] == "return rank_with(entries, {})", code[-1]


def test_there_is_one_ranking_implementation():
    """A second copy is how a learned prior decides a live engagement without anyone noticing."""
    source = inspect.getsource(target_selection)
    code_lines = [line for line in source.splitlines() if not line.strip().startswith("#")]
    assert sum(1 for line in code_lines if line.startswith("def rank_with(")) == 1
    # the scoring call exists once, inside rank_with
    assert sum(1 for line in code_lines if "score_target(" in line and "def " not in line) == 1


def test_nothing_that_dispatches_an_engagement_consumes_the_shadow():
    for name in ("select_targets", "candidates", "weights_evidence"):
        source = inspect.getsource(getattr(target_selection, name))
        assert "shadow_rank" not in source, f"{name} must not consult the shadow"


def test_an_empty_candidate_set_is_reported_not_crashed():
    report = shadow_rank([], {HOST_A: 10})
    assert report["live_order"] == [] and report["shadow_order"] == []
    assert report["top_would_change"] is False and report["considered"] == 0


def test_unauthorised_targets_are_excluded_from_both_orders():
    entries = [entry(HOST_A, highs=1), entry(HOST_B, mediums=3, authorisations=0)]
    report = shadow_rank(entries, {HOST_B: 10})
    assert report["live_order"] == [HOST_A]
    assert report["shadow_order"] == [HOST_A]
    assert report["deltas"] == []


def test_both_orders_are_deterministic_on_equal_scores():
    entries = [entry(HOST_B, highs=1), entry(HOST_A, highs=1)]
    report = shadow_rank(entries, {})
    assert report["live_order"] == sorted([HOST_A, HOST_B])
