# AI Risk Management Process

**Owner:** Sidique Jeleel (president@globaldigitalstreams.com) · **Adopted:** 1 December 2026 · **Review:** 1 June 2027
**Scope:** the platform's own AI systems. Five GPT-4.1 call sites are in live use: `reasoning/agent_loop.py`,
`reasoning/bridge.py`, `reasoning/kernel_agent_loop.py`, `reasoning/kernel_agent_runner.py` and
`reasoning/mission_orchestrator.py`. This document says nothing about a customer's AI estate.

## What the process is

The process is not a diagram. It is the loop the platform actually runs, and every step writes a record:

1. **Register the system.** Every model that is called from code is discovered from the code and recorded in
   `ai_models` with the file that calls it (`configured_in`). A model that runs but is not in the register is itself a
   finding.
2. **State what it is for.** Each system carries an intended purpose written from what its own code does, an
   accountable owner, the roles involved, an EU AI Act classification with its basis, and a recorded human oversight
   statement.
3. **Tier the action, not the model.** Risk is decided per tool call, not per model. Every invocation carries a
   `risk_class`, passes the governed tool gateway, receives a policy verdict, and any high-risk action waits for a
   human approval before it executes. An agent may propose anything; it may only execute what policy allows.
4. **Derive the risks.** `scripts/ops/ai_risk_cycle.py` derives the AI risk register from observed conditions, not
   from a workshop: a model in live use that is not approved, a system with no privacy assessment, a system with no
   recorded oversight, invocations that actually failed. Risks are keyed on a hash of system and category, so a re-run
   updates rather than duplicates, and a condition that goes away closes its risk with a timestamp.
5. **Snapshot, so there is a series.** Each run writes a posture snapshot. Historical points are backfilled from the AI
   control verdicts already recorded per day, so the series is made of measurements that happened.
6. **Evaluate.** Each run records an evaluation with findings and recommendations. An evaluation with no findings is
   refused by the collector, because one that found nothing did not look.
7. **Decide.** The platform scores and describes a risk. It never chooses a treatment. Treatment stays `undecided`
   until the owner decides, and the decision is recorded against the risk.

## How the process fails loudly

Each step has a collector that can return a verdict other than pass: an unregistered model, a system with no purpose or
owner, an unclassified system, a register with no snapshot series, a stale evaluation, an evaluation whose risk count no
longer matches the register. A control that can only ever pass is not a control.

## Limits, stated plainly

- **One person.** Every role in this process is held by the same person. There is no separation between the person who
  builds the system and the person who approves its risk. That is a real weakness of a one-person organisation and it
  is recorded rather than disguised.
- **Approval is not yet given.** All five systems are in live use and none carries an approval. That is recorded as a
  governance risk on each system, not smoothed over.
- **Cost per invocation is not recorded.** The benefit and cost assessment says so rather than estimating.
- **The oversight statement is a capability, not a proof.** It names who can stop an agent and how. Nobody has tested
  stopping one under load.
