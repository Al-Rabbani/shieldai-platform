"""Autonomy layers.

A1 self-initiation       — WHEN the platform acts        (conditions.py)
A2 self-chosen objective — WHAT it investigates          (objective.py, objective_proposer.py)
A2 proposer wiring       — the proposal turned into a dispatch decision (objective_dispatch.py)
A3 team formation        — WHO it delegates to, and why  (delegation.py)
                           how an agent ASKS for it          (delegation_tool.py)
                           wired into the mission as a pass  (mission_wiring.py)
A4 outcome learning      — HOW past results change the next choice (outcome.py)
                           wired to the pentest ranking's own evidence (learning_bridge.py)
                           persisted as a bounded advisory store (target_adjustments.py)
"""

from .conditions import (  # noqa: F401
    COMPARATORS,
    DEFAULT_CONDITIONS,
    VALID_SEVERITIES,
    Condition,
    Trigger,
    evaluate,
)
from .objective import (  # noqa: F401
    Objective,
    ProposalRejected,
    ScopeDecision,
    ScopeEntry,
    check_scope,
    gate,
    normalise_host,
    parse_proposal,
)
from .objective_proposer import build_prompt, extract_json  # noqa: F401
from .outcome import (  # noqa: F401
    INDEPENDENT_EVIDENCE,
    MAX_DELTA,
    MIN_SAMPLES,
    NEUTRAL_PRIOR,
    SELF_REFERENTIAL_EVIDENCE,
    ChoiceJudgement,
    LearningDecision,
    OutcomeRecord,
    apply_deltas,
    judge,
)
from .target_adjustments import (  # noqa: F401
    MAX_ADJUSTMENT,
    adjustment_for,
    delta_to_points,
    load_adjustments,
    save_adjustments,
)
from .learning_bridge import (  # noqa: F401
    ACTIONABLE_VERDICTS,
    YIELD_EVIDENCE_SOURCE,
    is_actionable,
    learn_from_evidence,
    records_from_evidence,
)
from .mission_wiring import (  # noqa: F401
    DelegationPlan,
    agents_holding,
    plan_delegations,
    run_delegation_pass,
)
from .delegation_tool import (  # noqa: F401
    DELEGATION_TOOL_NAME,
    MAX_INTENTS_PER_AGENT,
    IntentRecorder,
    available_capabilities,
    delegation_tool_definition,
    other_agent_capabilities,
    roster_for,
)
from .objective_dispatch import (  # noqa: F401
    DISPATCH,
    FALLBACK,
    SKIP,
    DispatchDecision,
    build_mission_goal,
    decide,
    select_agents,
    unavailable,
)
from .delegation import (  # noqa: F401
    MAX_DELEGATION_DEPTH,
    VALID_VERDICTS,
    DelegationDecision,
    DelegationLedger,
    DelegationRefused,
    DelegationRequest,
    DelegationResult,
    apply_result,
    check_delegation,
)

__all__ = [
    "COMPARATORS", "DEFAULT_CONDITIONS", "VALID_SEVERITIES", "Condition", "Trigger", "evaluate",
    "Objective", "ProposalRejected", "ScopeDecision", "ScopeEntry",
    "check_scope", "gate", "normalise_host", "parse_proposal",
    "build_prompt", "extract_json",
    "MAX_DELEGATION_DEPTH", "VALID_VERDICTS", "DelegationDecision", "DelegationLedger",
    "DelegationRefused", "DelegationRequest", "DelegationResult", "apply_result",
    "check_delegation",
    "INDEPENDENT_EVIDENCE", "MAX_DELTA", "MIN_SAMPLES", "NEUTRAL_PRIOR",
    "SELF_REFERENTIAL_EVIDENCE", "ChoiceJudgement", "LearningDecision", "OutcomeRecord",
    "apply_deltas", "judge",
    "ACTIONABLE_VERDICTS", "YIELD_EVIDENCE_SOURCE", "is_actionable",
    "learn_from_evidence", "records_from_evidence",
    "MAX_ADJUSTMENT", "adjustment_for", "delta_to_points", "load_adjustments", "save_adjustments",
    "DelegationPlan", "agents_holding", "plan_delegations", "run_delegation_pass",
    "DELEGATION_TOOL_NAME", "MAX_INTENTS_PER_AGENT", "IntentRecorder", "available_capabilities",
    "delegation_tool_definition", "other_agent_capabilities", "roster_for",
    "DISPATCH", "SKIP", "FALLBACK", "DispatchDecision", "build_mission_goal",
    "decide", "select_agents", "unavailable",
]
