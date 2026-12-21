"""A3 — the reasoning loop must be able to ASK for help, in a form the pass can gate.

Measured 21 December 2026: mission_wiring.py was correct and IDLE, because nothing ever
put a `delegation_intent` on an agent result. The loop had no way to express one, so the
gate never had anything to gate. These tests prove the missing half:

  POSITIVE   the loop offers request_delegation and records a structured intent
  POSITIVE   the recorded intent resolves through plan_delegations to a capable agent
  NEGATIVE   a capability nobody on the mission is offered is refused at the boundary
  NEGATIVE   a second request in the same run is refused, not silently dropped
  NEGATIVE   prose in a summary is NEVER read as intent
  SAFETY     the request never reaches the capability broker: it is not a tool call
  SAFETY     a read-only mission keeps the tool, because asking for help is not a write

No network, no database and no model: the OpenAI client is a scripted fake.
"""

from __future__ import annotations

import inspect
import json
import os

os.environ.setdefault("OPENAI_API_KEY", "test-not-a-real-key")

from gds_api.autonomy.delegation_tool import (  # noqa: E402
    DELEGATION_TOOL_NAME,
    IntentRecorder,
    available_capabilities,
    delegation_tool_definition,
    roster_for,
)
from gds_api.autonomy.mission_wiring import plan_delegations  # noqa: E402
from gds_api.reasoning.agent_loop import AgenticLoop  # noqa: E402
from gds_api.reasoning.tool_definitions import get_tool_names  # noqa: E402


# ---------------------------------------------------------------------------
# a scripted stand-in for the provider
# ---------------------------------------------------------------------------

class _Fn:
    def __init__(self, name, args):
        self.name = name
        self.arguments = json.dumps(args)


class _ToolCall:
    def __init__(self, index, name, args):
        self.id = f"call_{index}"
        self.type = "function"
        self.function = _Fn(name, args)


class _Message:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls or []


class _Choice:
    def __init__(self, message):
        self.message = message


class _Response:
    def __init__(self, message):
        self.choices = [_Choice(message)]
        self.usage = None


class _Completions:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.script:
            raise AssertionError("the fake provider was called more times than the script allows")
        return self.script.pop(0)


class _Chat:
    def __init__(self, script):
        self.completions = _Completions(script)


class FakeClient:
    def __init__(self, script):
        self.chat = _Chat(script)


def finish(text="done"):
    return _Response(_Message(content=text))


def call(name, args, index=0):
    return _Response(_Message(tool_calls=[_ToolCall(index, name, args)]))


ROSTER = {
    "ai-threat-hunter": ["security_headers_check", "get_findings"],
    "ai-remediation-director": ["nmap_scan", "get_findings"],
}

INTENT_ARGS = {
    "needs_capability": "nmap_scan",
    "task": "Confirm the port is reachable from the internet.",
    "why": "This agent is not offered nmap_scan.",
}


def build_loop(script, roster=ROSTER, allow_writes=True):
    loop = AgenticLoop("ai-vuln-director", allow_writes=allow_writes, delegation_roster=roster)
    loop.client = FakeClient(script)
    executed = []

    async def fake_execute(tool_name, args):
        executed.append(tool_name)
        return {"ok": True, "tool": tool_name}

    loop._execute_tool = fake_execute
    return loop, executed


def run(loop, goal="Investigate the open critical finding."):
    import asyncio

    return asyncio.run(loop.run(goal))


# ---------------------------------------------------------------------------
# the tool is offered only when a teammate exists
# ---------------------------------------------------------------------------

def test_the_tool_is_offered_when_a_teammate_exists():
    loop, _ = build_loop([finish()])
    run(loop)
    offered = [t["function"]["name"] for t in loop._with_delegation_tool(loop.get_tools(loop.agent_id))]
    assert DELEGATION_TOOL_NAME in offered


def test_the_tool_is_not_offered_when_the_agent_works_alone():
    loop, _ = build_loop([finish()], roster=None)
    assert loop._with_delegation_tool(loop.get_tools(loop.agent_id)) == loop.get_tools(loop.agent_id)


def test_the_definition_lists_only_capabilities_another_agent_holds():
    definition = delegation_tool_definition(ROSTER)
    description = definition["function"]["description"]
    assert "nmap_scan" in description and "security_headers_check" in description
    assert definition["function"]["parameters"]["required"] == ["needs_capability", "task", "why"]


def test_a_roster_with_nothing_in_it_offers_nothing():
    assert delegation_tool_definition({"ai-soc-director": []}) is None


# ---------------------------------------------------------------------------
# a real intent lands on the result, and nothing is executed
# ---------------------------------------------------------------------------

def test_a_recorded_intent_lands_on_the_agent_result():
    loop, executed = build_loop([call(DELEGATION_TOOL_NAME, INTENT_ARGS), finish()])
    result = run(loop)

    assert result.success is True
    assert result.delegation_intent == INTENT_ARGS, result.delegation_intent
    assert executed == [], f"the delegation request must never reach the broker: {executed}"


def test_the_model_is_told_the_request_was_not_run():
    loop, _ = build_loop([call(DELEGATION_TOOL_NAME, INTENT_ARGS), finish()])
    run(loop)
    second_call_messages = loop.client.chat.completions.calls[1]["messages"]
    tool_messages = [m for m in second_call_messages if m.get("role") == "tool"]
    assert tool_messages, "the model must receive a receipt for its request"
    receipt = json.loads(tool_messages[-1]["content"])
    assert receipt["recorded"] is True
    assert "NOT run" in receipt["reason"]


def test_a_delegation_request_does_not_disturb_a_real_tool_call_in_the_same_turn():
    turn_one = _Response(_Message(tool_calls=[
        _ToolCall(0, "get_findings", {"limit": 5}),
        _ToolCall(1, DELEGATION_TOOL_NAME, INTENT_ARGS),
    ]))
    loop, executed = build_loop([turn_one, finish()])
    result = run(loop)

    assert executed == ["get_findings"], executed
    assert result.delegation_intent == INTENT_ARGS


# ---------------------------------------------------------------------------
# refusals at the boundary
# ---------------------------------------------------------------------------

def test_a_capability_nobody_holds_is_refused_at_the_boundary():
    loop, executed = build_loop([call(DELEGATION_TOOL_NAME, dict(INTENT_ARGS, needs_capability="quantum_scan")), finish()])
    result = run(loop)

    assert result.delegation_intent is None
    assert executed == []
    receipt = json.loads([m for m in loop.client.chat.completions.calls[1]["messages"]
                          if m.get("role") == "tool"][-1]["content"])
    assert receipt["recorded"] is False
    assert "quantum_scan" in receipt["reason"]


def test_a_second_request_in_one_run_is_refused():
    loop, _ = build_loop([
        call(DELEGATION_TOOL_NAME, INTENT_ARGS),
        call(DELEGATION_TOOL_NAME, dict(INTENT_ARGS, needs_capability="security_headers_check"), index=1),
        finish(),
    ])
    result = run(loop)

    assert result.delegation_intent == INTENT_ARGS
    assert len(loop._intent_recorder.intents) == 1
    receipt = json.loads([m for m in loop.client.chat.completions.calls[2]["messages"]
                          if m.get("role") == "tool"][-1]["content"])
    assert receipt["recorded"] is False


def test_a_request_without_a_reason_is_refused():
    recorder = IntentRecorder(ROSTER, "ai-vuln-director")
    receipt = recorder.record({"needs_capability": "nmap_scan", "task": "do it", "why": "  "})
    assert receipt["recorded"] is False
    assert recorder.intent is None


def test_prose_is_never_read_as_an_intent():
    loop, _ = build_loop([finish("I could not finish; another agent should run nmap_scan for me.")])
    result = run(loop)
    assert result.delegation_intent is None


# ---------------------------------------------------------------------------
# safety properties
# ---------------------------------------------------------------------------

def test_a_read_only_mission_keeps_the_delegation_tool():
    loop, _ = build_loop([finish()], allow_writes=False)
    offered = [t["function"]["name"] for t in loop._with_delegation_tool(loop.get_tools(loop.agent_id))]
    assert DELEGATION_TOOL_NAME in offered, "asking a teammate for help is not a write"


def test_the_tool_is_added_after_the_read_only_filter():
    src = inspect.getsource(AgenticLoop.run)
    filter_at = src.index("read_only_tools(tools)")
    offer_at = src.index("self._with_delegation_tool(tools)")
    assert filter_at < offer_at, "the delegation tool must survive the read-only filter"


def test_the_offered_menu_is_copied_not_mutated():
    loop, _ = build_loop([finish()])
    before = len(loop.get_tools(loop.agent_id))
    loop._with_delegation_tool(loop.get_tools(loop.agent_id))
    assert len(loop.get_tools(loop.agent_id)) == before


# ---------------------------------------------------------------------------
# end to end: what the loop records is what the gate can act on
# ---------------------------------------------------------------------------

def test_a_recorded_intent_resolves_to_an_agent_that_is_actually_offered_the_capability():
    loop, _ = build_loop([call(DELEGATION_TOOL_NAME, INTENT_ARGS), finish()])
    result = run(loop)

    # The honest capability map: what each agent is actually OFFERED, not the catalogue view.
    capabilities = {agent: set(get_tool_names(agent)) for agent in
                    ("ai-vuln-director", "ai-remediation-director", "ai-soc-director")}

    plan = plan_delegations(
        [{"agent_id": result.agent_id, "success": True, "delegation_intent": result.delegation_intent}],
        capabilities,
        chain=("ai-vuln-director",),
        correlation_id="mission-test",
    )

    assert len(plan.requests) == 1, plan.as_record()
    request = plan.requests[0]
    assert request.to_agent == "ai-remediation-director"
    assert "nmap_scan" in capabilities[request.to_agent], "the delegate must be offered the capability"


def test_the_roster_a_loop_is_given_is_the_map_the_gate_checks():
    capabilities = {agent: set(get_tool_names(agent)) for agent in
                    ("ai-vuln-director", "ai-remediation-director")}
    roster = roster_for("ai-vuln-director", capabilities)
    assert available_capabilities(roster) == sorted(capabilities["ai-remediation-director"])
    assert "ai-vuln-director" not in roster, "an agent must never be offered its own capabilities as a delegation"


def test_the_orchestrator_builds_the_map_from_the_offered_menu():
    from gds_api.reasoning import mission_orchestrator

    src = inspect.getsource(mission_orchestrator)
    assert "get_tool_names(" in src, "the A3 map must come from the menu the loop offers"
    # reachable_tool_names() returned an identical 29 names for four different agents, which made the
    # capability check non-discriminating. It must not be the source of the A3 map.
    import re

    map_block = src[src.index("A3 capability map"):src.index("Step 3", src.index("A3 capability map"))]
    # Assert on the CODE, not on the prose. My own explanatory comment names reachable_tool_names, so a
    # plain substring check over the block matched the comment and failed while the code was correct -
    # the exact trap recorded on 2 Dec 2026: anchor on executable text, never on a mention.
    code_lines = [line for line in map_block.splitlines() if not line.strip().startswith("#")]
    assert not any("reachable_tool_names" in line for line in code_lines), code_lines
    assert any(re.search(r"mission_capabilities\[_agent_id\] = set\(get_tool_names", line)
               for line in code_lines), code_lines
