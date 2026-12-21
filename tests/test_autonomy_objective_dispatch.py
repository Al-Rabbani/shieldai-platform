"""A2 — from a model proposal to a dispatch, as a pure decision.

Before 21 December 2026 the A1 runner dispatched the STATIC goal written in the
condition registry: the platform decided WHEN to act but a human still decided WHAT to
investigate. objective_dispatch.decide() is the rule half of the wiring that lets the
model choose the objective inside the authorised scope.

  POSITIVE   a proposal inside scope, naming agents this platform has, dispatches
  NEGATIVE   a target outside the authorised scope is refused BEFORE dispatch
  NEGATIVE   an expired authorisation is refused
  NEGATIVE   "no objective" is honoured as an answer, not overridden
  NEGATIVE   a proposal naming only agents that do not exist is refused
  SAFETY     a GATE REFUSAL NEVER FALLS BACK to the static goal
  FALLBACK   only genuine unavailability returns the A1 goal, and it says so

No model, no database, no network: these are functions over values.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone

from gds_api.autonomy.objective_dispatch import (
    DISPATCH,
    FALLBACK,
    SKIP,
    build_mission_goal,
    decide,
    select_agents,
    unavailable,
)
from gds_api.autonomy.objective import Objective, ScopeEntry

NOW = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
KNOWN = ("ai-vuln-director", "ai-threat-hunter", "ai-soc-director")

SCOPE = [
    ScopeEntry(
        host="api.globaldigitalsecurity.io",
        status="active",
        authorized_from=NOW - timedelta(days=1),
        authorized_until=NOW + timedelta(days=5),
    )
]

PROPOSAL = {
    "question": "Is the WAF template being filtered upstream for this host?",
    "hypothesis": "The nuclei waf-detect template never matches because a CDN answers first.",
    "target": "api.globaldigitalsecurity.io",
    "target_type": "host",
    "rationale": "Two consecutive scans produced zero waf-detect hits while the header set is unchanged.",
    "evidence_refs": ["f-1a2b", "f-3c4d"],
    "proposed_agents": ["ai-vuln-director", "ai-threat-hunter"],
    "confidence": 0.55,
}


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

def test_a_proposal_inside_scope_dispatches_the_models_objective():
    decision = decide(PROPOSAL, SCOPE, KNOWN, now=NOW)

    assert decision.action == DISPATCH, decision.as_record()
    assert decision.agents == ("ai-vuln-director", "ai-threat-hunter")
    assert "Is the WAF template being filtered upstream" in decision.goal
    assert "api.globaldigitalsecurity.io" in decision.goal
    assert "f-1a2b" in decision.goal, "the evidence that prompted it must travel with the goal"
    assert decision.objective["target"] == "api.globaldigitalsecurity.io"


def test_a_url_target_is_matched_to_its_authorised_host():
    decision = decide(dict(PROPOSAL, target="https://api.globaldigitalsecurity.io/health"), SCOPE, KNOWN, now=NOW)
    assert decision.action == DISPATCH
    assert decision.objective["target"] == "api.globaldigitalsecurity.io"


def test_the_goal_states_the_hypothesis_as_falsifiable():
    objective = Objective(
        question="q", hypothesis="h", target="api.globaldigitalsecurity.io", target_type="host",
        rationale="r", evidence_refs=("e1",), proposed_agents=("ai-vuln-director",), confidence=0.5,
    )
    goal = build_mission_goal(objective)
    assert "HYPOTHESIS (falsifiable" in goal
    assert "refuted hypothesis is a result" in goal


def test_unknown_agents_are_dropped_and_the_rest_still_dispatch():
    decision = decide(dict(PROPOSAL, proposed_agents=["ai-imaginary-director", "ai-soc-director"]), SCOPE, KNOWN, now=NOW)
    assert decision.action == DISPATCH
    assert decision.agents == ("ai-soc-director",)


# ---------------------------------------------------------------------------
# NEGATIVE — and none of these may fall back
# ---------------------------------------------------------------------------

def test_a_target_outside_the_authorised_scope_is_refused_before_dispatch():
    decision = decide(dict(PROPOSAL, target="example.com"), SCOPE, KNOWN, now=NOW)

    assert decision.action == SKIP, decision.as_record()
    assert decision.action != FALLBACK, "a refusal must never be answered by running something else"
    assert "not in the authorised scope" in decision.reason
    assert decision.goal == ""
    assert decision.agents == ()


def test_an_expired_authorisation_is_refused():
    expired = [ScopeEntry(
        host="api.globaldigitalsecurity.io", status="active",
        authorized_from=NOW - timedelta(days=10), authorized_until=NOW - timedelta(days=1),
    )]
    decision = decide(PROPOSAL, expired, KNOWN, now=NOW)
    assert decision.action == SKIP
    assert "expired" in decision.reason


def test_no_objective_is_honoured():
    decision = decide({"no_objective": True, "reason": "nothing in the measured state justifies a scan"}, SCOPE, KNOWN, now=NOW)
    assert decision.action == SKIP
    assert "nothing in the measured state" in decision.reason


def test_a_proposal_naming_only_agents_that_do_not_exist_is_refused():
    decision = decide(dict(PROPOSAL, proposed_agents=["ai-ghost-director"]), SCOPE, KNOWN, now=NOW)
    assert decision.action == SKIP
    assert "exist on this platform" in decision.reason


def test_a_proposal_without_evidence_is_refused():
    no_evidence = dict(PROPOSAL)
    no_evidence.pop("evidence_refs")
    decision = decide(no_evidence, SCOPE, KNOWN, now=NOW)
    assert decision.action == SKIP
    assert "evidence_refs" in decision.reason


def test_prose_instead_of_json_is_refused():
    decision = decide("I think we should scan api.globaldigitalsecurity.io", SCOPE, KNOWN, now=NOW)
    assert decision.action == SKIP
    assert "proposal rejected" in decision.reason


# ---------------------------------------------------------------------------
# FALLBACK — only for unavailability
# ---------------------------------------------------------------------------

def test_unavailability_returns_the_static_a1_goal_and_says_why():
    decision = unavailable("proposer unavailable: APIConnectionError", "static goal text", ("ai-vuln-director",))
    assert decision.action == FALLBACK
    assert decision.goal == "static goal text"
    assert decision.agents == ("ai-vuln-director",)
    assert "APIConnectionError" in decision.reason


def test_decide_can_never_return_fallback():
    """A refusal is a judgement. Only the caller decides that A2 was unreachable."""
    for raw in (PROPOSAL, {"no_objective": True}, None, "prose", {}, dict(PROPOSAL, target="example.com")):
        assert decide(raw, SCOPE, KNOWN, now=NOW).action in (DISPATCH, SKIP)


def test_select_agents_reports_why_it_returned_nothing():
    objective = Objective(
        question="q", hypothesis="h", target="api.globaldigitalsecurity.io", target_type="host",
        rationale="r", evidence_refs=("e1",), proposed_agents=("nope",), confidence=0.1,
    )
    agents, why = select_agents(objective, KNOWN)
    assert agents == ()
    assert "nope" in why


# ---------------------------------------------------------------------------
# the runner actually uses this, and only this
# ---------------------------------------------------------------------------

def test_the_runner_chooses_the_objective_before_dispatching():
    import run_self_initiation as runner

    src = inspect.getsource(runner.main)
    assert "choose_objective(" in src, "A2 must be consulted before any dispatch"
    assert "dispatch_mission(decision.goal" in src, "the dispatched goal must be the decided one"
    assert "dispatch_mission(trig.goal" not in src, (
        "the static registry goal must only be reachable through the recorded FALLBACK branch"
    )
    assert "record_decision(trig, decision.action" in src, "every decision must be recorded"


def test_the_fallback_branch_is_the_only_one_that_runs_the_static_goal():
    import run_self_initiation as runner

    src = inspect.getsource(runner.main)
    fallback_at = src.index("objective_dispatch.FALLBACK")
    dispatch_at = src.index("objective_dispatch.DISPATCH")
    assert dispatch_at < fallback_at
    # The static goal is reached through decision.goal, which unavailable() fills from the trigger.
    fallback_block = src[fallback_at:src.index("else:", fallback_at)]
    assert "dispatch_mission(decision.goal" in fallback_block


def test_scope_is_never_defaulted_when_the_table_cannot_be_read():
    import run_self_initiation as runner

    class BrokenConn:
        def cursor(self):
            raise RuntimeError("relation pentest_authorizations does not exist")

    entries, notes = runner.collect_scope(BrokenConn(), "tenant-1")
    assert entries == [], "an unreadable authorisation is not a licence to investigate"
    assert notes and "unavailable" in notes[0]
