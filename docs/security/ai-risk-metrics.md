# AI Risk Metrics: the Selected Approach

**Owner:** Sidique Jeleel, Global Digital Security · **Version:** 1.0 · **Status:** selected approach, adopted 30 November 2026 · **Next review:** 30 May 2027

## Why this document exists

NIST AI RMF MEASURE-1.1 asks for the metrics selected to assess AI risk, and why those and not others. The platform has
been recording AI invocations since 22 November, but the choice of what to record was never written down, so nobody
could tell a deliberate measurement from an accident of what the code happened to log. This document is that choice.

It is deliberately narrow. It names the five metrics that exist, says what each is good for, and states plainly what is
**not** measured, because an AI metrics list that implies it covers output quality when it only counts invocations is
worse than no list.

## The systems covered

Five GPT-4.1 call sites are in live use, all recorded in the AI system registry (`ai_models`), each with an intended
purpose, an accountable owner and a recorded EU AI Act classification: the core agentic reasoning loop, the task
execution bridge, the kernel-memory agent loop, the kernel agent runner, and the mission orchestrator. All five are
classified `limited_risk` on the stated basis that cybersecurity operations are not listed in Annex III, and all five
carry a named human who can stop them.

## The five metrics

| Metric | Source | What it answers | Why this one |
|---|---|---|---|
| Invocation count per system | `ai_invocations` rows per `model` and `configured_in` | Is the system being used at all, and where | A system nobody invokes has no risk to manage and a system invoked far more than expected is the first sign of a loop, a retry storm or abuse |
| Outcome status | `ai_invocations.status` | How often a run fails | A rising failure rate is the earliest measurable sign of a broken model path, a bad prompt or a provider problem, and it is the only quality signal that is unambiguous |
| Risk class distribution | `ai_invocations.risk_class` | What proportion of runs are high-risk | Risk treatment effort should follow this distribution, not the total count; it is how resourcing is argued with a number |
| Duration | `ai_invocations.duration_seconds` (p50, p95) | Whether latency is degrading | A model path that slows without failing is a cost and availability problem that status alone never shows |
| Model attribution | `ai_invocations.model` and the kernel process id per run | Which model and which run produced an action | Required for any investigation: an agent action that cannot be traced to an invocation cannot be reviewed |

## What is deliberately not measured, and why

- **Output correctness and hallucination.** Nothing in the platform evaluates whether a model's answer was right. The
  agent loop records that it ran and what tools it chose; it does not grade the result. Claiming an accuracy metric
  would be inventing one.
- **Prompt-injection and jailbreak attempts against these systems.** Prompt-attack detection exists for the AI security
  surface (`prompt_attacks`), but it is not wired to these five call sites, so their exposure is unmeasured rather than
  zero.
- **Training and fine-tuning data lineage.** All five use a hosted external model; no training data is processed or held
  by this platform, so data-lineage metrics would measure nothing here.
- **Bias and fairness.** These systems rank and route security findings, not people. No protected attribute is an input,
  so fairness metrics would be measurement theatre. This is a statement about scope, not a claim of fairness.
- **Drift.** A hosted model changes under you without notice. Nothing compares today's outputs with last month's, so
  drift is unmeasured and is the most significant gap in this list.

## How these metrics are used

The evaluation that accompanies this document reads the metrics over a rolling window, records what it found, and
states what it could not measure. An evaluation that reports "all healthy" while drift, correctness and injection
exposure are unmeasured would be a false assurance, so the evaluation record carries those gaps alongside the numbers.

## Review

Reviewed every six months, and whenever a call site is added or a model provider changes. A new system is added to the
registry with its purpose and owner before it is used, not after.
