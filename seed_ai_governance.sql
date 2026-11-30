-- Seed the governance record on the five AI call sites that are actually in use.
-- Every value below comes from what the code at that path does, read from its own docstring. Idempotent: only fills
-- what is empty, so a later correction by a person is never overwritten by a re-run.

UPDATE ai_models SET
    system_key = 'core-agent-reasoning-loop',
    intended_purpose = 'The core agentic reasoning loop: agents use GPT-4.1 function calling to decide which tools to use and in what order. There is no pre-programmed routing, so the model''s choice determines what the agent does next.',
    accountable_owner = 'president@globaldigitalstreams.com',
    owner_assigned_at = coalesce(owner_assigned_at, now()),
    cross_disciplinary_roles = '{"accountable_owner": "president@globaldigitalstreams.com", "system_owner": "president@globaldigitalstreams.com", "security_review": "president@globaldigitalstreams.com", "data_protection": "president@globaldigitalstreams.com", "note": "One person holds every role in this company. Recorded plainly rather than inventing a team; the separation of duties a larger organisation would show does not exist here and is not claimed."}'::jsonb,
    eu_ai_act_class = 'limited_risk',
    classification_basis = 'Cybersecurity operations are not listed in Annex III of the EU AI Act, so this is not a high-risk AI system on its face. It does take autonomous tool actions, so transparency and a named human who can stop it are recorded rather than a high-risk claim being invented.',
    data_classes = ARRAY['internal', 'confidential'],
    human_oversight = 'Every tool call passes the governed tool gateway with a policy verdict, and high-risk actions require human approval before execution. The accountable owner can stop the loop.',
    metrics_approach_ref = 'docs/security/ai-risk-metrics.md',
    governance_reviewed_at = now()
WHERE configured_in = 'reasoning/agent_loop.py' AND system_key IS NULL;

UPDATE ai_models SET
    system_key = 'task-execution-bridge',
    intended_purpose = 'Bridge between the LLM reasoning engine and the existing execution layer: when a task is dequeued it runs through the LLM reasoning loop instead of the pre-programmed routing it used before.',
    accountable_owner = 'president@globaldigitalstreams.com',
    owner_assigned_at = coalesce(owner_assigned_at, now()),
    cross_disciplinary_roles = '{"accountable_owner": "president@globaldigitalstreams.com", "system_owner": "president@globaldigitalstreams.com", "security_review": "president@globaldigitalstreams.com", "data_protection": "president@globaldigitalstreams.com", "note": "One person holds every role in this company. Recorded plainly rather than inventing a team; the separation of duties a larger organisation would show does not exist here and is not claimed."}'::jsonb,
    eu_ai_act_class = 'limited_risk',
    classification_basis = 'Not an Annex III high-risk use. It routes an already-authorised task into a reasoning loop, so the action set is unchanged; transparency and oversight are recorded.',
    data_classes = ARRAY['internal'],
    human_oversight = 'The task was authorised before dequeue; the reasoning loop it enters is the one under kernel policy gating.',
    metrics_approach_ref = 'docs/security/ai-risk-metrics.md',
    governance_reviewed_at = now()
WHERE configured_in = 'reasoning/bridge.py' AND system_key IS NULL;

UPDATE ai_models SET
    system_key = 'kernel-memory-agent-loop',
    intended_purpose = 'Drop-in replacement for the standard agent loop that uses the kernel MemoryManager for automatic context management, so what the model sees is governed by kernel memory rather than an ad-hoc prompt.',
    accountable_owner = 'president@globaldigitalstreams.com',
    owner_assigned_at = coalesce(owner_assigned_at, now()),
    cross_disciplinary_roles = '{"accountable_owner": "president@globaldigitalstreams.com", "system_owner": "president@globaldigitalstreams.com", "security_review": "president@globaldigitalstreams.com", "data_protection": "president@globaldigitalstreams.com", "note": "One person holds every role in this company. Recorded plainly rather than inventing a team; the separation of duties a larger organisation would show does not exist here and is not claimed."}'::jsonb,
    eu_ai_act_class = 'limited_risk',
    classification_basis = 'Not an Annex III high-risk use. It changes how context is assembled, not what the agent is permitted to do; oversight is inherited from the loop it replaces.',
    data_classes = ARRAY['internal', 'confidential'],
    human_oversight = 'Inherits the kernel policy gate of the loop it replaces; the accountable owner can stop the loop.',
    metrics_approach_ref = 'docs/security/ai-risk-metrics.md',
    governance_reviewed_at = now()
WHERE configured_in = 'reasoning/kernel_agent_loop.py' AND system_key IS NULL;

UPDATE ai_models SET
    system_key = 'kernel-agent-runner',
    intended_purpose = 'Wraps GPT-4.1 reasoning with kernel-managed memory. Each invocation creates a kernel process (APCB) with a unique PID so the run is attributable after the fact.',
    accountable_owner = 'president@globaldigitalstreams.com',
    owner_assigned_at = coalesce(owner_assigned_at, now()),
    cross_disciplinary_roles = '{"accountable_owner": "president@globaldigitalstreams.com", "system_owner": "president@globaldigitalstreams.com", "security_review": "president@globaldigitalstreams.com", "data_protection": "president@globaldigitalstreams.com", "note": "One person holds every role in this company. Recorded plainly rather than inventing a team; the separation of duties a larger organisation would show does not exist here and is not claimed."}'::jsonb,
    eu_ai_act_class = 'limited_risk',
    classification_basis = 'Not an Annex III high-risk use. It provides process attribution for agent runs, which is an accountability measure rather than a higher-risk capability.',
    data_classes = ARRAY['internal', 'confidential'],
    human_oversight = 'Each run carries a kernel process id, so any action can be traced to the invocation that produced it; the accountable owner can stop the run.',
    metrics_approach_ref = 'docs/security/ai-risk-metrics.md',
    governance_reviewed_at = now()
WHERE configured_in = 'reasoning/kernel_agent_runner.py' AND system_key IS NULL;

UPDATE ai_models SET
    system_key = 'mission-orchestrator',
    intended_purpose = 'Multi-agent mission orchestration: async missions that return a mission id immediately, with agent-to-agent messaging through a shared kernel memory namespace.',
    accountable_owner = 'president@globaldigitalstreams.com',
    owner_assigned_at = coalesce(owner_assigned_at, now()),
    cross_disciplinary_roles = '{"accountable_owner": "president@globaldigitalstreams.com", "system_owner": "president@globaldigitalstreams.com", "security_review": "president@globaldigitalstreams.com", "data_protection": "president@globaldigitalstreams.com", "note": "One person holds every role in this company. Recorded plainly rather than inventing a team; the separation of duties a larger organisation would show does not exist here and is not claimed."}'::jsonb,
    eu_ai_act_class = 'limited_risk',
    classification_basis = 'Not an Annex III high-risk use. It coordinates agents that are each already gated, so it does not widen what any single agent may do; oversight is recorded because it can start several at once.',
    data_classes = ARRAY['internal', 'confidential'],
    human_oversight = 'Each mission returns a mission id and every agent it starts runs under its own policy gate; the accountable owner can stop the mission.',
    metrics_approach_ref = 'docs/security/ai-risk-metrics.md',
    governance_reviewed_at = now()
WHERE configured_in = 'reasoning/mission_orchestrator.py' AND system_key IS NULL;
