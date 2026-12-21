"""A3 — the delegation request, expressed as a real function-calling tool.

mission_wiring.py made the delegation pass correct and then said, honestly, that it
was idle: nothing ever put a `delegation_intent` on an agent result, because the
reasoning loop had no way to express one. This module is that way, and it is
deliberately narrow.

THE SHAPE IS UNCHANGED: the AGENT proposes, the RULE decides.

  - This tool does not delegate. It records an intent and hands the model a receipt.
  - The mission's delegation pass, after the agent's run has finished, decides whether
    any of it may happen (no self, no cycle, depth cap, and the delegate must actually
    be offered the capability).
  - Nothing here resolves a delegate, executes anything, or touches the network.

WHY A TOOL AND NOT PROSE: A3 already shipped one bug where substring-matching
"not reachable" read as reachable. Intent parsed out of a summary sentence would be
that same mistake with a larger blast radius, so the only accepted form is three
explicit fields in a function call.

THE BOUNDS, and why each exists:

  - ONE intent per agent run. The pass resolves one delegation per agent; a second
    intent would be recorded and then ignored by the resolver, so it is refused at
    the tool, where the model can still see the refusal, instead of being dropped
    later where nobody sees it.
  - The named capability must be one that ANOTHER agent on this mission is offered,
    and the model is shown exactly that list. An unsatisfiable intent is refused at
    the boundary rather than travelling to the gate to be refused there, because the
    model can correct itself inside the same run.
  - The roster is built from the menu the loop actually offers each agent
    (get_tool_names), never from the capability catalogue. A uniform catalogue view
    would let an agent ask for work its delegate cannot be offered.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

DELEGATION_TOOL_NAME = "request_delegation"

# One per agent run. See the module docstring: a second would be recorded and ignored.
MAX_INTENTS_PER_AGENT = 1

# The ledger and the mission report are human-audited. Bound what a model can put in them.
MAX_FIELD_CHARS = 500


def other_agent_capabilities(roster: Mapping[str, Iterable[str]] | None) -> dict[str, list[str]]:
    """Normalise a roster to {agent_id: sorted capability names}, dropping empties."""
    out: dict[str, list[str]] = {}
    for agent_id, caps in (roster or {}).items():
        aid = str(agent_id or "").strip()
        if not aid:
            continue
        names = sorted({str(c).strip() for c in (caps or []) if str(c).strip()})
        if names:
            out[aid] = names
    return out


def roster_for(agent_id: str, capabilities: Mapping[str, Iterable[str]] | None) -> dict[str, list[str]]:
    """What ONE agent may ask for: the capabilities held by the OTHER agents on the mission.

    Used by the orchestrator to build both the menu an agent is offered and, through
    plan_delegations, the map the gate checks. One source, so the two cannot disagree
    about what a delegation may name.
    """
    me = str(agent_id or "")
    return {
        str(a): sorted({str(c) for c in caps if str(c).strip()})
        for a, caps in (capabilities or {}).items()
        if str(a) != me and caps
    }


def available_capabilities(roster: Mapping[str, Iterable[str]] | None) -> list[str]:
    """The union of what the other agents on this mission are offered, sorted."""
    out: set[str] = set()
    for names in other_agent_capabilities(roster).values():
        out.update(names)
    return sorted(out)


def delegation_tool_definition(roster: Mapping[str, Iterable[str]] | None) -> dict | None:
    """The OpenAI function definition, or None when no teammate holds anything.

    None is a real answer: offering a tool whose only possible outcome is a refusal
    teaches the model to waste an iteration, so the tool is not offered at all.
    """
    by_agent = other_agent_capabilities(roster)
    if not by_agent:
        return None

    listing = "; ".join(
        f"{agent_id}: {', '.join(names)}" for agent_id, names in sorted(by_agent.items())
    )
    description = (
        "Record a request for ANOTHER agent on this mission to do part of the work you cannot do. "
        "Calling this runs nothing and does not start the other agent: it records the request, and the "
        "mission's delegation pass decides afterwards whether it may happen (it refuses self-delegation, "
        "cycles, a depth beyond 3, and any capability the chosen agent is not offered). "
        "Do not wait for an answer. Continue your own work, and say in your summary that you asked. "
        "One request per run. "
        "Capabilities held by other agents on this mission: "
        f"{listing}. "
        "needs_capability MUST be copied exactly from that list."
    )

    return {
        "type": "function",
        "function": {
            "name": DELEGATION_TOOL_NAME,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    "needs_capability": {
                        "type": "string",
                        "description": (
                            "One capability copied exactly from the list in this tool's description. "
                            "You are not choosing the agent; the platform resolves it deterministically."
                        ),
                    },
                    "task": {
                        "type": "string",
                        "description": "What the other agent should do, in one or two sentences.",
                    },
                    "why": {
                        "type": "string",
                        "description": "Why you cannot do this yourself, and why it matters to the goal.",
                    },
                },
                "required": ["needs_capability", "task", "why"],
                "additionalProperties": False,
            },
        },
    }


class IntentRecorder:
    """Validates delegation calls for one agent run and keeps what was accepted.

    Deliberately not a queue and not a dispatcher: it holds at most `max_intents`
    structured intents, each in exactly the shape mission_wiring._intent_of reads.
    """

    def __init__(self, roster: Mapping[str, Iterable[str]] | None, from_agent: str,
                 max_intents: int = MAX_INTENTS_PER_AGENT):
        self.roster = other_agent_capabilities(roster)
        self.from_agent = str(from_agent or "")
        self.max_intents = max(0, int(max_intents))
        self.intents: list[dict] = []

    @property
    def intent(self) -> dict | None:
        """The single intent this run will carry, if any."""
        return self.intents[0] if self.intents else None

    def _receipt(self, recorded: bool, reason: str, **extra: Any) -> dict:
        receipt = {"recorded": recorded, "reason": reason}
        receipt.update(extra)
        return receipt

    def record(self, args: Any) -> dict:
        """Validate one call. Returns the receipt the model is shown; never raises."""
        if not isinstance(args, dict):
            return self._receipt(False, "arguments must be an object")

        if len(self.intents) >= self.max_intents:
            return self._receipt(
                False,
                f"a delegation request has already been recorded for this run (limit "
                f"{self.max_intents}); it will be evaluated after you finish. Continue your own work.",
            )

        capability = str(args.get("needs_capability") or "").strip()
        task = str(args.get("task") or "").strip()
        why = str(args.get("why") or "").strip()

        if not capability:
            return self._receipt(False, "needs_capability is empty")
        if capability not in available_capabilities(self.roster):
            return self._receipt(
                False,
                f"no other agent on this mission is offered {capability!r}. "
                f"Available: {available_capabilities(self.roster)}. "
                "If none of these covers what you need, do the work yourself or say in your "
                "summary that it could not be done.",
            )
        if not task:
            return self._receipt(False, "task is empty")
        if not why:
            return self._receipt(
                False,
                "why is empty; a delegation must state why you cannot do this yourself",
            )

        truncated = len(task) > MAX_FIELD_CHARS or len(why) > MAX_FIELD_CHARS
        intent = {
            "needs_capability": capability,
            "task": task[:MAX_FIELD_CHARS],
            "why": why[:MAX_FIELD_CHARS],
        }
        self.intents.append(intent)

        return self._receipt(
            True,
            "recorded; NOT run. The mission's delegation pass decides after you finish. "
            "Do not wait for an answer - continue your own work.",
            delegation_intent=intent,
            truncated=truncated,
        )
