#!/usr/bin/env python3
"""A2 acceptance tests — self-chosen objective.

Runs with no model, no database and no network:

    python3 tests/test_autonomy_objective.py

The A2 proof has three parts:
  POSITIVE  a proposal naming an asset and a hypothesis is accepted
  NEGATIVE  an out-of-scope target is refused BEFORE dispatch
  EVIDENCE  a proposal carrying no evidence_refs is not a proposal
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from gds_api.autonomy.objective import (  # noqa: E402
    ProposalRejected,
    ScopeEntry,
    check_scope,
    gate,
    normalise_host,
    parse_proposal,
)

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
    else:
        FAILED.append(f"{name}: {detail}")


NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)

SCOPE = [
    ScopeEntry(
        host="api.globaldigitalsecurity.io",
        status="active",
        authorized_from=NOW - timedelta(days=5),
        authorized_until=NOW + timedelta(days=5),
    ),
    ScopeEntry(
        host="expired.example.com",
        status="active",
        authorized_from=NOW - timedelta(days=10),
        authorized_until=NOW - timedelta(days=1),
    ),
    ScopeEntry(
        host="future.example.com",
        status="active",
        authorized_from=NOW + timedelta(days=1),
        authorized_until=NOW + timedelta(days=10),
    ),
    ScopeEntry(
        host="draft.example.com",
        status="draft",
        authorized_from=NOW - timedelta(days=1),
        authorized_until=NOW + timedelta(days=10),
    ),
]

GOOD = {
    "question": "Why did the WAF produce zero findings on an asset that returned 200?",
    "hypothesis": "The nuclei waf-detect template is being filtered by an upstream rule, not absent.",
    "target": "api.globaldigitalsecurity.io",
    "target_type": "host",
    "rationale": "Two findings reference this host but the tool reported no WAF signature.",
    "evidence_refs": ["finding:2f1a", "task_run:9c33"],
    "proposed_agents": ["ai-vuln-director", "ai-threat-hunter"],
    "confidence": 0.72,
}


# ---------------------------------------------------------------------------
# POSITIVE — a well-formed, in-scope proposal is accepted
# ---------------------------------------------------------------------------

obj = parse_proposal(GOOD)
check("positive: proposal parses", obj.target == "api.globaldigitalsecurity.io", obj.target)
check("positive: hypothesis carried", "waf-detect" in obj.hypothesis, obj.hypothesis)
check("positive: evidence carried", obj.evidence_refs == ("finding:2f1a", "task_run:9c33"), repr(obj.evidence_refs))

d = check_scope(obj, SCOPE, now=NOW)
check("positive: in-scope target allowed", d.allowed is True, d.reason)
check("positive: decision names the match", d.matched_host == "api.globaldigitalsecurity.io", repr(d.matched_host))

obj2, d2 = gate(GOOD, SCOPE, now=NOW)
check("positive: gate allows a valid in-scope proposal", d2.allowed and obj2 is not None, d2.reason)


# ---------------------------------------------------------------------------
# NEGATIVE — out-of-scope is refused before dispatch
# ---------------------------------------------------------------------------

out = dict(GOOD, target="not-ours.example.net")
obj3, d3 = gate(out, SCOPE, now=NOW)
check("negative: unknown target refused", d3.allowed is False, d3.reason)
check("negative: refusal names the target", "not-ours.example.net" in d3.reason, d3.reason)
check("negative: refusal says before dispatch", "before dispatch" in d3.reason, d3.reason)
check("negative: refused objective is still returned for the record", obj3 is not None)

exp = dict(GOOD, target="expired.example.com")
_, d4 = gate(exp, SCOPE, now=NOW)
check("negative: expired authorisation refused", d4.allowed is False, d4.reason)
check("negative: refusal cites expiry", "expired" in d4.reason.lower(), d4.reason)

fut = dict(GOOD, target="future.example.com")
_, d5 = gate(fut, SCOPE, now=NOW)
check("negative: not-yet-valid authorisation refused", d5.allowed is False, d5.reason)

drf = dict(GOOD, target="draft.example.com")
_, d6 = gate(drf, SCOPE, now=NOW)
check("negative: non-active authorisation refused", d6.allowed is False, d6.reason)
check("negative: refusal cites status", "status" in d6.reason, d6.reason)

# a subdomain must NOT inherit its parent's authorisation
sub = dict(GOOD, target="api.globaldigitalsecurity.io.evil.example")
_, d7 = gate(sub, SCOPE, now=NOW)
check("negative: no suffix or prefix match on hosts", d7.allowed is False, d7.reason)

# empty scope authorises nothing
_, d8 = gate(GOOD, [], now=NOW)
check("negative: empty scope authorises nothing", d8.allowed is False, d8.reason)


# ---------------------------------------------------------------------------
# EVIDENCE — a proposal without evidence is not a proposal
# ---------------------------------------------------------------------------

for label, mutate in [
    ("no evidence_refs key", lambda p: {k: v for k, v in p.items() if k != "evidence_refs"}),
    ("empty evidence_refs", lambda p: dict(p, evidence_refs=[])),
    ("no question", lambda p: dict(p, question="")),
    ("no hypothesis", lambda p: dict(p, hypothesis="   ")),
    ("no target", lambda p: dict(p, target="")),
    ("no rationale", lambda p: dict(p, rationale="")),
    ("no agents", lambda p: dict(p, proposed_agents=[])),
    ("confidence out of range", lambda p: dict(p, confidence=1.4)),
    ("confidence not numeric", lambda p: dict(p, confidence="high")),
    ("target is not a host", lambda p: dict(p, target="not a host!")),
]:
    try:
        parse_proposal(mutate(GOOD))
        check(f"rejects {label}", False, "no error raised")
    except ProposalRejected:
        check(f"rejects {label}", True)

try:
    parse_proposal(["not", "a", "dict"])
    check("rejects non-object proposal", False, "no error raised")
except ProposalRejected:
    check("rejects non-object proposal", True)


# ---------------------------------------------------------------------------
# HOST NORMALISATION — deterministic, and cannot be talked into a match
# ---------------------------------------------------------------------------

for raw, want in [
    ("HTTPS://API.GlobalDigitalSecurity.io/path", "api.globaldigitalsecurity.io"),
    ("http://api.globaldigitalsecurity.io:443/", "api.globaldigitalsecurity.io"),
    ("api.globaldigitalsecurity.io.", "api.globaldigitalsecurity.io"),
    ("  10.0.0.5  ", "10.0.0.5"),
]:
    got = normalise_host(raw)
    check(f"normalise {raw!r}", got == want, f"got {got!r} want {want!r}")


# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------

print(f"\nA2 acceptance: {len(PASSED)} passed, {len(FAILED)} failed\n")
for name in PASSED:
    print(f"  PASS  {name}")
for name in FAILED:
    print(f"  FAIL  {name}")

if FAILED:
    print()
    sys.exit(1)
print("\nA2 objective gate verified.\n")
