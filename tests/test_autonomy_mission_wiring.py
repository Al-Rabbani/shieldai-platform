#!/usr/bin/env python3
"""A3 wiring acceptance tests — the delegation pass inside a mission.

Runs with no Redis, no model and no host:

    python3 tests/test_autonomy_mission_wiring.py

The wiring proof has four parts:
  POSITIVE   a structured intent becomes a gated request, resolved to a capable agent
  NEGATIVE   no intent means no delegation — the pass is honest about being idle
  NEGATIVE   prose is NEVER parsed into intent
  RESILIENCE a delegate that crashes is recorded as a failure, not raised
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from gds_api.autonomy.mission_wiring import (  # noqa: E402
    agents_holding,
    plan_delegations,
    run_delegation_pass,
)

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
    else:
        FAILED.append(f"{name}: {detail}")


CAPS = {
    "ai-vuln-director": {"nmap", "nuclei", "cisa_kev"},
    "ai-threat-hunter": {"nmap", "nuclei", "ioc_lookup"},
    "ai-cloud-director": {"aws_iam_scan"},
    "ai-soc-director": {"alert_triage"},
}


def result(agent_id, **kw):
    base = {"agent_id": agent_id, "success": True, "summary": "done"}
    base.update(kw)
    return base


INTENT = {"needs_capability": "nuclei", "task": "Confirm the port is reachable.",
          "why": "The vuln agent cannot test reachability itself."}


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

check("capability lookup is sorted", agents_holding(CAPS, "nuclei") == ["ai-threat-hunter", "ai-vuln-director"],
      repr(agents_holding(CAPS, "nuclei")))
check("capability lookup excludes non-holders", agents_holding(CAPS, "aws_iam_scan") == ["ai-cloud-director"],
      repr(agents_holding(CAPS, "aws_iam_scan")))

plan = plan_delegations([result("ai-vuln-director", delegation_intent=INTENT)], CAPS)
check("positive: one request planned", len(plan.requests) == 1, str(len(plan.requests)))
req = plan.requests[0]
check("positive: requester is preserved", req.from_agent == "ai-vuln-director", req.from_agent)
check("positive: delegate holds the capability", req.to_agent == "ai-threat-hunter", req.to_agent)
check("positive: capability carried", req.requires_capability == "nuclei", req.requires_capability)
check("positive: task carried", "reachable" in req.task, req.task)
check("positive: nothing refused", plan.refusals == (), repr(plan.refusals))
check("positive: plan is recordable", plan.as_record()["permitted"][0]["to"] == "ai-threat-hunter",
      repr(plan.as_record()))

# determinism: same intent, same delegate, every time
for _ in range(3):
    again = plan_delegations([result("ai-vuln-director", delegation_intent=INTENT)], CAPS)
    check("positive: resolution is deterministic", again.requests[0].to_agent == "ai-threat-hunter",
          again.requests[0].to_agent)


# ---------------------------------------------------------------------------
# NEGATIVE — no intent, no delegation
# ---------------------------------------------------------------------------

idle = plan_delegations([result("ai-vuln-director"), result("ai-soc-director")], CAPS)
check("no intent: nothing planned", idle.requests == (), repr(idle.requests))
check("no intent: nothing refused", idle.refusals == (), repr(idle.refusals))
check("no intent: nothing ignored", idle.ignored == (), repr(idle.ignored))
check("no intent: the pass is honestly idle", idle.as_record() == {"permitted": [], "refused": [], "ignored": []},
      repr(idle.as_record()))


# ---------------------------------------------------------------------------
# NEGATIVE — PROSE IS NEVER PARSED
# ---------------------------------------------------------------------------

# an agent SAYS it needs nuclei in its summary, but emits no structured intent
prose_only = result(
    "ai-vuln-director",
    summary="I cannot finish: I need nuclei and would like ai-threat-hunter to take this.",
)
prose_plan = plan_delegations([prose_only], CAPS)
check("prose is not parsed into intent", prose_plan.requests == (), repr(prose_plan.requests))
check("prose produces no ignored entry either", prose_plan.ignored == (), repr(prose_plan.ignored))

# a malformed intent is reported, not acted on
for label, intent, expect in [
    ("no capability named", {"task": "x", "why": "y"}, "needs_capability"),
    ("capability nobody holds", {"needs_capability": "teleport", "task": "x", "why": "y"}, "no other agent holds"),
]:
    p = plan_delegations([result("ai-vuln-director", delegation_intent=intent)], CAPS)
    check(f"malformed intent ignored: {label}", p.requests == (), repr(p.requests))
    check(f"malformed intent explained: {label}", len(p.ignored) == 1, repr(p.ignored))
    check(f"reason mentions it: {label}", expect in p.ignored[0][1], p.ignored[0][1])

# the only holder is the requester itself, so it cannot delegate to itself
solo = {"ai-soc-director": {"alert_triage"}}
p_solo = plan_delegations(
    [result("ai-soc-director", delegation_intent={"needs_capability": "alert_triage", "task": "t", "why": "w"})],
    solo,
)
check("self-only capability is not delegated to self", p_solo.requests == (), repr(p_solo.requests))
check("self-only capability is explained", "no other agent holds" in p_solo.ignored[0][1], p_solo.ignored[0][1])


# ---------------------------------------------------------------------------
# RESILIENCE — a crashing delegate does not kill the mission
# ---------------------------------------------------------------------------

async def run_ok(agent_id, task, context):
    return {"success": True, "verdict": "confirmed", "summary": "Port is reachable.",
            "tool_calls": [{"tool": "nuclei"}], "evidence_refs": ["task_run:1"]}


async def run_crash(agent_id, task, context):
    raise RuntimeError("container failed to start")


results_ok, ledger_ok = asyncio.run(run_delegation_pass(plan, run_ok))
check("resilience: a good delegate produces one result", len(results_ok) == 1, str(len(results_ok)))
check("resilience: success recorded", results_ok[0].succeeded is True)
check("resilience: verdict carried", results_ok[0].verdict == "confirmed", results_ok[0].verdict)
check("resilience: tool calls counted", results_ok[0].tool_calls == 1, str(results_ok[0].tool_calls))
check("resilience: evidence carried", results_ok[0].evidence_refs == ("task_run:1",), repr(results_ok[0].evidence_refs))
check("resilience: ledger records the delegation", len(ledger_ok["delegations"]) == 1, repr(ledger_ok["delegations"]))

results_crash, ledger_crash = asyncio.run(run_delegation_pass(plan, run_crash))
check("resilience: a crashing delegate does not raise", len(results_crash) == 1, str(len(results_crash)))
check("resilience: the crash is recorded as a failure", results_crash[0].succeeded is False)
check("resilience: the crash is inconclusive, not confirmed",
      results_crash[0].verdict == "inconclusive", results_crash[0].verdict)
check("resilience: the crash reason is captured",
      "RuntimeError" in results_crash[0].summary, results_crash[0].summary)

# refusals are recorded in the ledger even though nothing ran
blocked = plan_delegations(
    [result("ai-vuln-director", delegation_intent=INTENT)],
    CAPS,
    chain=("ai-threat-hunter", "ai-vuln-director"),   # delegate already in the chain
)
check("a cycle at the wiring level is refused", blocked.requests == (), repr(blocked.requests))
check("the cycle refusal is kept", len(blocked.refusals) == 1, repr(blocked.refusals))
check("the cycle refusal states why", "cycle" in blocked.refusals[0][1].reason.lower(),
      blocked.refusals[0][1].reason)


# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------

print(f"\nA3 wiring acceptance: {len(PASSED)} passed, {len(FAILED)} failed\n")
for name in PASSED:
    print(f"  PASS  {name}")
for name in FAILED:
    print(f"  FAIL  {name}")

if FAILED:
    print()
    sys.exit(1)
print("\nA3 wiring verified — gated, deterministic, prose-blind, crash-tolerant.\n")
