"""A2 — the proposer.

Turns measured state into a candidate objective by asking the model what is worth
investigating. Everything the model returns is untrusted until it has passed
objective.gate(), which validates the shape and refuses out-of-scope targets.

This module is deliberately thin. It builds the prompt, calls the model, and pulls
a JSON object out of the reply. It makes no decisions.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

SYSTEM_PROMPT = """You are the objective selector for an authorised security platform.

You are given measured state and a list of assets that are ALREADY AUTHORISED.
Your job is to choose the single most valuable thing to investigate next and state
why, as a hypothesis that could turn out to be wrong.

Hard rules:
- The target MUST be copied exactly from the authorised list. You cannot propose a
  target that is not on it, and you cannot widen it to a parent or subdomain.
- Every objective must cite the specific evidence that prompted it, by id.
- State a hypothesis, not a conclusion. "The WAF template is filtered upstream" is a
  hypothesis. "The asset has no WAF" is a conclusion you have not earned.
- If nothing in the measured state justifies an investigation, return
  {"no_objective": true, "reason": "..."} and propose nothing. Proposing nothing is
  a valid and often correct answer.

Reply with a single JSON object and no other text."""

USER_TEMPLATE = """MEASURED STATE
{measured}

AUTHORISED TARGETS (the only permitted values for "target")
{scope}

CANDIDATE EVIDENCE
{candidates}

Return one JSON object with exactly these keys:
  question        what you are trying to find out, in one sentence
  hypothesis      a falsifiable statement you expect to be true
  target          copied exactly from the authorised targets list
  target_type     host, ip, url or repository
  rationale       why this objective outranks the others
  evidence_refs   array of evidence ids from the candidate list
  proposed_agents array of agent ids best suited to this
  confidence      number between 0 and 1

Or, if no investigation is warranted:
  {{"no_objective": true, "reason": "..."}}"""

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> dict:
    """Pull a JSON object out of a model reply.

    Models fence their JSON, prefix it with a sentence, or both. This takes the
    first object it can parse and raises rather than guessing.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("model returned no text")

    candidates: list[str] = []
    for block in _FENCE.findall(text):
        candidates.append(block.strip())
    candidates.append(text.strip())

    # last resort: the outermost braces
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed

    raise ValueError(f"no JSON object found in model reply: {text[:200]!r}")


def build_prompt(measured: dict, scope_hosts: list[str], candidates: list[dict]) -> str:
    """Render the user message. Deterministic, so it can be diffed in review."""
    scope_block = "\n".join(f"  - {h}" for h in sorted(scope_hosts)) or "  (none - propose nothing)"

    cand_block = "\n".join(
        f"  - id={c.get('id')} type={c.get('type')} severity={c.get('severity')} "
        f"asset={c.get('asset')} title={c.get('title')}"
        for c in candidates
    ) or "  (none)"

    return USER_TEMPLATE.format(
        measured=json.dumps(measured, indent=2, sort_keys=True, default=str),
        scope=scope_block,
        candidates=cand_block,
    )


async def propose(client: Any, model: str, measured: dict, scope_hosts: list[str],
                  candidates: list[dict], *, tenant_id: Any = None,
                  call_site: str = "autonomy/objective_proposer") -> dict:
    """Ask the model for one objective. Returns raw, untrusted output.

    THE COST IS RECORDED BEFORE THE REPLY IS READ. This is a direct provider call, and
    a direct call that records nothing is exactly the defect llm_cost.py exists to end
    (measured 23 Nov 2026: $1.08 of bookkeeping against 203 missions of real spend).
    Found by that module's own guard on 21 Dec 2026, the day after this call site was
    written - which is the guard doing its job.

    `tenant_id` is passed in, never inferred: cost_records is FORCE-RLS, so a row
    written without a tenant would vanish silently. record_llm_cost refuses and logs
    when the tenant is missing, and its failure never raises into the caller: losing
    the bookkeeping must not lose the objective.
    """
    from gds_api.llm_cost import record_llm_cost

    _started = time.perf_counter()
    response = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_prompt(measured, scope_hosts, candidates)},
        ],
        temperature=0.1,
        max_tokens=1200,
    )
    await record_llm_cost(
        tenant_id=tenant_id,
        model=model,
        usage=getattr(response, "usage", None),
        latency_ms=(time.perf_counter() - _started) * 1000,
        call_site=call_site,
    )
    return extract_json(response.choices[0].message.content or "")
