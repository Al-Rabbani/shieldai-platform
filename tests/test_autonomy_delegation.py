#!/usr/bin/env python3
"""A3 acceptance tests — team formation.

Runs with no Redis, no model and no database:

    python3 tests/test_autonomy_delegation.py

The A3 proof has three parts:
  POSITIVE  a capable agent may be delegated to, and the chain extends
  NEGATIVE  self-delegation, cycles, runaway depth and capability mismatch are refused
  PROOF     the delegator's next decision is DIFFERENT because of what came back
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from gds_api.autonomy.delegation import (  # noqa: E402
    MAX_DELEGATION_DEPTH,
    DelegationLedger,
    DelegationRequest,
    DelegationResult,
    apply_result,
    check_delegation,
)

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
    else:
        FAILED.append(f"{name}: {detail}")


CAPS = {
    "ai-vuln-director": {"nmap", "nuclei", "cisa_kev", "security_headers"},
    "ai-threat-hunter": {"nmap", "nuclei", "ioc_lookup"},
    "ai-cloud-director": {"aws_iam_scan", "cloud_posture"},
    "ai-remediation-director": {"patch_apply", "config_change"},
    "ai-soc-director": {"alert_triage"},
}


def req(**kw) -> DelegationRequest:
    base = dict(
        from_agent="ai-vuln-director",
        to_agent="ai-threat-hunter",
        task="Confirm whether the exposed port is reachable from the internet.",
        why="The vulnerability agent found the port but cannot test reachability.",
        requires_capability="nuclei",
        chain=(),
        correlation_id="corr-1",
    )
    base.update(kw)
    return DelegationRequest(**base)


# ---------------------------------------------------------------------------
# POSITIVE
# ---------------------------------------------------------------------------

d = check_delegation(req(), CAPS)
check("positive: capable delegate allowed", d.allowed is True, d.reason)
check("positive: decision states the capability", "nuclei" in d.reason, d.reason)
check("positive: depth is zero at origin", d.depth == 0, str(d.depth))

r0 = req()
led = DelegationLedger()
led.record(r0, d)
chain1 = led.next_chain(r0)
check("positive: chain carries both agents", chain1 == ("ai-vuln-director", "ai-threat-hunter"), repr(chain1))

# a second hop from the delegate is allowed
r1 = req(from_agent="ai-threat-hunter", to_agent="ai-cloud-director",
         requires_capability="aws_iam_scan", chain=chain1)
d1 = check_delegation(r1, CAPS)
check("positive: second hop allowed", d1.allowed is True, d1.reason)
check("positive: depth increments on the second hop", d1.depth == 1, str(d1.depth))


# ---------------------------------------------------------------------------
# NEGATIVE — self, cycle, depth, capability, unknown
# ---------------------------------------------------------------------------

d_self = check_delegation(req(to_agent="ai-vuln-director"), CAPS)
check("negative: self-delegation refused", d_self.allowed is False, d_self.reason)
check("negative: self refusal says so", "itself" in d_self.reason, d_self.reason)

# A -> B, then B tries to ask A again
d_cycle = check_delegation(
    req(from_agent="ai-threat-hunter", to_agent="ai-vuln-director",
        requires_capability="nuclei", chain=chain1),
    CAPS,
)
check("negative: cycle refused", d_cycle.allowed is False, d_cycle.reason)
check("negative: cycle refusal names the chain", "cycle" in d_cycle.reason.lower(), d_cycle.reason)

# walk the chain until the depth cap refuses
deep_chain: tuple[str, ...] = ()
allowed_hops = 0
led_depth = DelegationLedger()
for i in range(6):
    hop = req(from_agent=f"agent-{i}", to_agent=f"agent-{i+1}", chain=deep_chain)
    caps = dict(CAPS)
    caps[f"agent-{i}"] = {"nuclei"}
    caps[f"agent-{i+1}"] = {"nuclei"}
    dec = check_delegation(hop, caps)
    if dec.allowed:
        allowed_hops += 1
        led_depth.record(hop, dec)
        deep_chain = led_depth.next_chain(hop)
    else:
        check("negative: depth cap refuses a runaway chain", True)
        check("negative: depth refusal cites the cap", "cap" in dec.reason, dec.reason)
        break
else:
    check("negative: depth cap refuses a runaway chain", False, "never refused")

check("negative: depth cap allows exactly max_depth hops", allowed_hops == MAX_DELEGATION_DEPTH, str(allowed_hops))

d_cap = check_delegation(req(requires_capability="patch_apply"), CAPS)
check("negative: capability mismatch refused", d_cap.allowed is False, d_cap.reason)
check("negative: mismatch names the missing capability", "patch_apply" in d_cap.reason, d_cap.reason)
check("negative: mismatch lists what the agent does hold", "nuclei" in d_cap.reason, d_cap.reason)

d_unknown = check_delegation(req(to_agent="agent-that-does-not-exist"), CAPS)
check("negative: unknown agent refused", d_unknown.allowed is False, d_unknown.reason)

check("negative: empty task refused", check_delegation(req(task="  "), CAPS).allowed is False)
check("negative: missing reason refused", check_delegation(req(why=""), CAPS).allowed is False)


# ---------------------------------------------------------------------------
# LEDGER — refusals are kept, not dropped
# ---------------------------------------------------------------------------

led2 = DelegationLedger()
led2.record(req(), check_delegation(req(), CAPS))
led2.record(req(requires_capability="patch_apply"),
            check_delegation(req(requires_capability="patch_apply"), CAPS))
check("ledger: keeps the allowed delegation", len(led2.delegations()) == 1, str(len(led2.delegations())))
check("ledger: keeps the refusal", len(led2.refusals()) == 1, str(len(led2.refusals())))
check("ledger: refusal carries its reason", bool(led2.refusals()[0]["reason"]))
check("ledger: refusal carries provenance", led2.refusals()[0]["from_agent"] == "ai-vuln-director")


# ---------------------------------------------------------------------------
# PROOF — the delegate's answer changes what the delegator does next
# ---------------------------------------------------------------------------

def decide_next(state: dict) -> str:
    """A delegator's decision, modelled on the real flow.

    With no delegated answer it cannot yet tell whether the port is reachable, so it
    escalates for a human. With an answer it can act on the evidence.
    """
    findings = state.get("delegated_findings") or []
    if not findings:
        return "escalate_to_human"
    last = findings[-1]
    if not last.get("succeeded"):
        return "retry_delegation"
    # Switch on the structured verdict, never on prose.
    verdict = last.get("verdict")
    if verdict == "confirmed":
        return "open_incident"
    if verdict == "refuted":
        return "downgrade_and_close"
    return "gather_more_evidence"


before = {"open_critical": 1}
decision_before = decide_next(before)

# the delegate comes back confirming reachability
result = DelegationResult(
    request=req(),
    succeeded=True,
    verdict="confirmed",
    summary="Port 8443 is reachable from the internet and serves the vulnerable build.",
    evidence_refs=("task_run:7a21",),
    tool_calls=2,
)
after = apply_result(before, result)
decision_after = decide_next(after)

check("proof: decision differs because of the delegate's answer",
      decision_before != decision_after, f"{decision_before} == {decision_after}")
check("proof: before the answer the delegator escalates", decision_before == "escalate_to_human", decision_before)
check("proof: after the answer the delegator acts on evidence", decision_after == "open_incident", decision_after)
check("proof: the finding is carried with provenance",
      after["delegated_findings"][0]["from"] == "ai-threat-hunter",
      repr(after["delegated_findings"]))
check("proof: evidence travels with the answer",
      after["delegated_findings"][0]["evidence_refs"] == ["task_run:7a21"],
      repr(after["delegated_findings"][0]["evidence_refs"]))
check("proof: original state is not mutated", "delegated_findings" not in before)

# a refuted answer must lead somewhere different again
refuted = DelegationResult(
    request=req(), succeeded=True,
    verdict="refuted",
    summary="Port is filtered upstream; not reachable.",
    evidence_refs=("task_run:7a22",),
)
decision_refuted = decide_next(apply_result(before, refuted))
check("proof: a refuted hypothesis produces a different decision again",
      decision_refuted == "downgrade_and_close", decision_refuted)
check("proof: all three outcomes are distinct",
      len({decision_before, decision_after, decision_refuted}) == 3,
      f"{decision_before}/{decision_after}/{decision_refuted}")


# ---------------------------------------------------------------------------
# VERDICT IS A CLOSED SET — prose cannot be misread as a confirmation
# ---------------------------------------------------------------------------

try:
    DelegationResult(request=req(), succeeded=True, summary="x", verdict="probably")
    check("rejects a verdict outside the closed set", False, "no error raised")
except ValueError:
    check("rejects a verdict outside the closed set", True)

inconclusive = DelegationResult(request=req(), succeeded=True, verdict="inconclusive",
                                summary="Could not determine reachability.")
check("inconclusive verdict leads to more evidence, not a guess",
      decide_next(apply_result(before, inconclusive)) == "gather_more_evidence",
      decide_next(apply_result(before, inconclusive)))


# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------

print(f"\nA3 acceptance: {len(PASSED)} passed, {len(FAILED)} failed\n")
for name in PASSED:
    print(f"  PASS  {name}")
for name in FAILED:
    print(f"  FAIL  {name}")

if FAILED:
    print()
    sys.exit(1)
print("\nA3 delegation gate verified.\n")
