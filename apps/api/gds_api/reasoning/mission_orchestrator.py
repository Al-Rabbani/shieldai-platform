#!/usr/bin/env python3
"""
GDS Kernel Phase 6 — Multi-Agent Mission Orchestration (v2)
Features:
  - Async mission execution (returns mission_id immediately, poll for status)
  - Agent-to-agent IPC through shared kernel memory namespace
  - Persistent mission memory (PostgreSQL — survives API restarts)
  - Sync mode still available (default for backward compat)
"""
import sys
import os
import logging
import time
import uuid
import asyncio
import json
import threading
from datetime import UTC, datetime
from typing import Dict, Any, List, Optional
from gds_api.llm_cost import record_llm_cost

logger = logging.getLogger("gds.kernel.mission")

# Import kernel
KERNEL_AVAILABLE = False
MemorySegmentType = None
try:
    from gds_kernel.kernel_router import get_kernel
    from gds_kernel.memory import MemorySegmentType as _MST
    MemorySegmentType = _MST
    KERNEL_AVAILABLE = True
except Exception as e:
    logger.warning("Kernel not available: %s" % e)

# Import agent runner
try:
    from gds_api.reasoning.kernel_agent_runner import run_kernel_agent_runner
    AGENT_RUNNER_AVAILABLE = True
except Exception as e:
    logger.warning("Agent runner not available: %s" % e)
    AGENT_RUNNER_AVAILABLE = False

# ═══════════════════════════════════════════════════════════
# FEATURE 2: In-memory mission registry (for async polling)
# ═══════════════════════════════════════════════════════════
_MISSIONS: Dict[str, Dict[str, Any]] = {}
_MISSIONS_LOCK = threading.Lock()

# ═══════════════════════════════════════════════════════════
# FEATURE 4: PostgreSQL persistence
# ═══════════════════════════════════════════════════════════
DB_AVAILABLE = False
try:
    import psycopg2
    DB_AVAILABLE = True
except ImportError:
    pass

def _get_db():
    """Get PostgreSQL connection."""
    if not DB_AVAILABLE:
        return None
    try:
        db_url = os.getenv("DATABASE_URL", "")
        return psycopg2.connect(db_url)
    except Exception as e:
        logger.debug("DB connection failed: %s" % e)
        return None

def _ensure_mission_table():
    """Create mission_results table if it doesn't exist."""
    conn = _get_db()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS mission_results (
                mission_id VARCHAR(64) PRIMARY KEY,
                goal TEXT NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'running',
                plan JSONB,
                agent_results JSONB,
                unified_report TEXT,
                mission_pid VARCHAR(128),
                total_tool_calls INTEGER DEFAULT 0,
                successful_agents INTEGER DEFAULT 0,
                total_agents INTEGER DEFAULT 0,
                duration_ms INTEGER,
                kernel_managed BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT NOW(),
                completed_at TIMESTAMP
            );
        """)
        conn.commit()
        logger.info("mission_results table ensured")
    except Exception as e:
        logger.error("Failed to create mission_results table: %s" % e)
    finally:
        conn.close()

def _persist_mission(mission_data: Dict[str, Any]):
    """Persist mission to PostgreSQL through the verified service scope (Phase C).

    Explicit tenant/repository identity comes only from the server-owned
    scope; missing identity fails closed with no ambient fallback."""
    from gds_api.security_scope import (SecurityScopeError,
                                        resolve_service_scope,
                                        scoped_mission_persist,
                                        service_scope_configured)
    if not service_scope_configured():
        logger.error("Mission persist failed closed: service security scope not configured")
        return
    try:
        scoped_mission_persist(mission_data, resolve_service_scope())
        logger.info("Mission %s persisted to PostgreSQL (tenant-scoped)" % mission_data.get("mission_id"))
    except SecurityScopeError as e:
        logger.error("Mission persist failed closed: %s" % e)


def _load_mission_from_db(mission_id: str) -> Optional[Dict[str, Any]]:
    """Load a mission from PostgreSQL through the verified service scope."""
    from gds_api.security_scope import (SecurityScopeError,
                                        resolve_service_scope,
                                        scoped_mission_load,
                                        service_scope_configured)
    if not service_scope_configured():
        logger.error("Mission load failed closed: service security scope not configured")
        return None
    try:
        data = scoped_mission_load(mission_id, resolve_service_scope())
        if not data:
            return None
        # Parse JSON fields
        if data.get("plan"):
            data["plan"] = json.loads(data["plan"]) if isinstance(data["plan"], str) else data["plan"]
        if data.get("agent_results"):
            data["agent_results"] = json.loads(data["agent_results"]) if isinstance(data["agent_results"], str) else data["agent_results"]
        return data
    except SecurityScopeError as e:
        logger.error("Mission load failed closed: %s" % e)
        return None

# Initialize table on import# Initialize table on import
_ensure_mission_table()

# ═══════════════════════════════════════════════════════════
# Agent catalog
# ═══════════════════════════════════════════════════════════
AGENT_CATALOG = {
    "ai-vuln-director": {
        "tools": ["nmap_scan", "cisa_kev_check", "osv_check", "security_headers_check"],
        "specialty": "Vulnerability scanning, CVE analysis, CISA KEV tracking",
        "use_when": "Scanning for vulnerabilities, checking CVEs, security headers"
    },
    "ai-cloud-director": {
        "tools": ["aws_iam_scan"],
        "specialty": "Cloud security, IAM analysis, CIEM, privilege escalation",
        "use_when": "AWS cloud scanning, IAM audit, privilege analysis"
    },
    "ai-threat-hunter": {
        "tools": ["nmap_scan", "nuclei_scan", "security_headers_check"],
        "specialty": "Threat hunting, attack surface mapping, active reconnaissance",
        "use_when": "Hunting for threats, attack surface analysis, reconnaissance"
    },
    "ai-incident-commander": {
        "tools": ["get_findings", "store_finding"],
        "specialty": "Incident response, finding triage, evidence collection",
        "use_when": "Investigating incidents, triaging findings, evidence collection"
    },
    "ai-remediation-director": {
        "tools": ["get_findings", "store_finding"],
        "specialty": "Remediation planning, patch prioritization, fix tracking",
        "use_when": "Planning remediation, prioritizing patches, tracking fixes"
    },
    "ai-soc-director": {
        "tools": ["get_findings", "cisa_kev_check"],
        "specialty": "SOC operations, alert triage, security monitoring",
        "use_when": "SOC summary, alert triage, security monitoring overview"
    },
    "ai-compliance-director": {
        "tools": ["get_findings"],
        "specialty": "Compliance assessment, audit preparation, framework mapping",
        "use_when": "Compliance checking, audit prep, framework mapping"
    },
    "ai-chief-ciso": {
        "tools": ["get_findings"],
        "specialty": "Executive risk assessment, board reporting, strategic decisions",
        "use_when": "Executive summary, board report, risk assessment"
    },
}

# ═══════════════════════════════════════════════════════════
# Mission planning
# ═══════════════════════════════════════════════════════════
async def plan_mission(goal: str, model: str = "gpt-4.1", tenant_id: Any = None,
                      mission_id: Any = None) -> Dict[str, Any]:
    """Use GPT-4.1 to plan which agents to invoke."""
    agent_descriptions = "\n".join([
        "- %s: %s (Use when: %s)" % (aid, info["specialty"], info["use_when"])
        for aid, info in AGENT_CATALOG.items()
    ])
    
    planning_prompt = """You are the GDS OS Mission Planner. Given a security goal, decide which AI agents to invoke and in what order.

Available agents:
%s

Rules:
1. Select 1-5 agents that are most relevant to the goal
2. If agents are independent (no dependencies), they run in parallel
3. If one agent's output is needed by another, mark them as sequential
4. Assign a specific sub-goal to each agent
5. Choose an aggregator agent to synthesize the final report

Respond with JSON only, no markdown:
{
  "agents": ["agent_id1", "agent_id2"],
  "parallel": true,
  "steps": [{"agent": "agent_id", "goal": "specific sub-goal for this agent"}],
  "aggregator": "agent_id for final synthesis",
  "rationale": "brief explanation"
}""" % agent_descriptions
    
    try:
        import openai
        from dotenv import load_dotenv
        load_dotenv("/opt/.env")
        client = openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        
        _call_started = time.perf_counter()
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": planning_prompt},
                {"role": "user", "content": "Goal: %s" % goal}
            ],
            temperature=0.1,
            max_tokens=1000,
            response_format={"type": "json_object"}
        )
        await record_llm_cost(
            tenant_id=tenant_id,
            mission_id=mission_id,
            model=model,
            usage=getattr(response, "usage", None),
            latency_ms=(time.perf_counter() - _call_started) * 1000,
            call_site="reasoning/mission_orchestrator.plan_mission",
        )
        plan = json.loads(response.choices[0].message.content)
        logger.info("Mission plan: %d agents, parallel=%s" % (len(plan.get("agents", [])), plan.get("parallel", False)))
        return plan
    except Exception as e:
        logger.error("Mission planning failed: %s" % e)
        return _fallback_plan(goal)

def _fallback_plan(goal: str) -> Dict[str, Any]:
    """Keyword-based agent selection fallback."""
    goal_lower = goal.lower()
    agents, steps = [], []
    
    if any(kw in goal_lower for kw in ["vuln", "cve", "scan", "kev", "nmap", "headers"]):
        agents.append("ai-vuln-director")
        steps.append({"agent": "ai-vuln-director", "goal": "Run vulnerability scans: nmap, CISA KEV, security headers"})
    if any(kw in goal_lower for kw in ["cloud", "aws", "iam", "privilege"]):
        agents.append("ai-cloud-director")
        steps.append({"agent": "ai-cloud-director", "goal": "Scan AWS IAM for misconfigurations"})
    if any(kw in goal_lower for kw in ["threat", "hunt", "recon", "attack surface"]):
        agents.append("ai-threat-hunter")
        steps.append({"agent": "ai-threat-hunter", "goal": "Hunt for threats: nmap, nuclei, security headers"})
    if any(kw in goal_lower for kw in ["incident", "investigate", "triage"]):
        agents.append("ai-incident-commander")
        steps.append({"agent": "ai-incident-commander", "goal": "Review and triage all security findings"})
    if any(kw in goal_lower for kw in ["compliance", "audit", "soc2", "pci", "iso"]):
        agents.append("ai-compliance-director")
        steps.append({"agent": "ai-compliance-director", "goal": "Assess compliance status against frameworks"})
    if any(kw in goal_lower for kw in ["executive", "board", "report", "summary", "risk score"]):
        agents.append("ai-chief-ciso")
        steps.append({"agent": "ai-chief-ciso", "goal": "Provide executive risk assessment"})
    if not agents:
        agents = ["ai-vuln-director", "ai-threat-hunter"]
        steps = [
            {"agent": "ai-vuln-director", "goal": "Run nmap scan, CISA KEV check, and security headers check"},
            {"agent": "ai-threat-hunter", "goal": "Run nmap and nuclei scan for threats and attack surface"}
        ]
    return {"agents": agents, "parallel": True, "steps": steps, "aggregator": "ai-chief-ciso", "rationale": "Fallback keyword-based"}

# ═══════════════════════════════════════════════════════════
# FEATURE 3: Agent-to-agent IPC through kernel memory
# ═══════════════════════════════════════════════════════════
def _store_shared_finding(mission_pid: str, agent_id: str, finding: str, importance: float = 0.6):
    """Store a finding in the shared mission context for other agents to read."""
    if not KERNEL_AVAILABLE:
        return
    try:
        kernel = get_kernel()
        mem = getattr(kernel, 'memory')
        mem.allocate(
            process_id=mission_pid,
            content="[FINDING from %s] %s" % (agent_id, finding[:2000]),
            segment_type=MemorySegmentType.TOOL_RESULT,
            importance=importance
        )
        logger.debug("Shared finding stored by %s in mission %s" % (agent_id, mission_pid))
    except Exception as e:
        logger.debug("Failed to store shared finding: %s" % e)

def _get_shared_findings(mission_pid: str, max_findings: int = 10) -> str:
    """Read shared findings from the mission context for an agent to use."""
    if not KERNEL_AVAILABLE:
        return ""
    try:
        kernel = get_kernel()
        mem = getattr(kernel, 'memory')
        stats = mem.get_memory_stats(mission_pid)
        if stats.get("error") or stats.get("segment_count", 0) <= 2:
            return ""  # Only system prompt + plan exist, no agent findings yet
        
        # Build context from mission memory
        cw = mem.context_windows.get(mission_pid)
        if not cw:
            return ""
        
        findings = []
        for seg in cw.segments.values():
            if seg.segment_type == MemorySegmentType.TOOL_RESULT and "[FINDING" in seg.content:
                findings.append(seg.content[:500])
        
        if findings:
            return "\n\n--- SHARED FINDINGS FROM OTHER AGENTS ---\n" + "\n".join(findings[:max_findings])
        return ""
    except Exception as e:
        logger.debug("Failed to get shared findings: %s" % e)
        return ""

# ═══════════════════════════════════════════════════════════
# Core mission execution
# ═══════════════════════════════════════════════════════════
async def _governed_agent_result(agent_id: str, goal: str, context: Dict[str, Any],
                                 capabilities: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Run one mission agent through the governed reasoning loop.

    19 Nov 2026: every agent in a mission used the kernel runner, which has no tenant identity,
    so governed tools answered GOVERNED_CAPABILITY_REQUIRED (measured on mission-9f1f78657ba1:
    2 agents, 5 tool calls, all refused). This is the single place both the parallel and the
    sequential branch execute an agent, so the fix cannot drift apart again.
    """
    from gds_api.reasoning.bridge import reasoning_bridge
    from gds_api.autonomy.delegation_tool import roster_for

    governed = await reasoning_bridge.execute_task(
        agent_id, goal, context,
        tenant_id=context.get("tenant_id"), user_id=context.get("user_id"),
        delegation_roster=roster_for(agent_id, capabilities) or None,
    )
    return {
        "success": governed.success,
        "agent_id": governed.agent_id,
        "goal": governed.goal,
        "summary": governed.summary,
        "iterations": governed.iterations,
        "duration_ms": governed.duration_ms,
        "error": governed.error,
        "pid": getattr(governed, "pid", None),
        "kernel_managed": False,
        # A3: the structured intent this agent recorded, if it asked for help. Gated after the run, never
        # during it. None is the normal case and is not an error.
        "delegation_intent": getattr(governed, "delegation_intent", None),
        "tool_calls": [
            {"tool": tc.tool_name, "arguments": tc.arguments,
             "result": tc.result, "duration_ms": tc.duration_ms}
            for tc in governed.tool_calls
        ],
    }


async def execute_mission(
    goal: str,
    context: Optional[Dict[str, Any]] = None,
    model: str = "gpt-4.1",
    max_agents_parallel: int = 5,
    mission_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute a multi-agent mission (sync mode)."""
    start_time = time.time()
    if not mission_id:
        mission_id = "mission-%s" % uuid.uuid4().hex[:12]
    context = context or {}
    
    # Update mission status
    with _MISSIONS_LOCK:
        _MISSIONS[mission_id] = {
            "mission_id": mission_id,
            "goal": goal,
            "status": "planning",
            "started_at": time.time(),
            "agent_results": [],
        }
    
    logger.info("Mission %s started: %s" % (mission_id, goal[:100]))
    
    # Step 1: Plan
    plan = await plan_mission(goal, model, tenant_id=context.get("tenant_id"), mission_id=mission_id)
    with _MISSIONS_LOCK:
        _MISSIONS[mission_id]["plan"] = plan
        _MISSIONS[mission_id]["status"] = "executing"
    
    # Step 2: Allocate shared mission context
    mission_pid = "mission-%s" % mission_id
    if KERNEL_AVAILABLE:
        try:
            kernel = get_kernel()
            mem = getattr(kernel, 'memory')
            mem.allocate(mission_pid, "Mission: %s" % goal, MemorySegmentType.SYSTEM_PROMPT, 1.0)
            mem.allocate(mission_pid, "Plan: %s" % json.dumps(plan), MemorySegmentType.WORKING, 0.8)
        except Exception as e:
            logger.warning("Mission context alloc failed: %s" % e)
    
    # Step 3: Execute agents
    agent_results = []
    steps = plan.get("steps", [])
    parallel = plan.get("parallel", False)

    # A3 capability map. Built ONCE, here, before any agent runs, and used for two things: the roster
    # each agent is offered (who it may ask for what) and the gate the delegation pass applies afterwards.
    # Two maps would drift, and a drift means an agent asks for something the gate then refuses.
    #
    # THE SOURCE MATTERS. It is get_tool_names(agent_id) - the menu the loop actually offers that agent -
    # and NOT reachable_tool_names(), which is a capability-catalogue view. Measured 21 Dec 2026:
    # reachable_tool_names returned the SAME 29 names for ai-vuln-director, ai-threat-hunter,
    # ai-cloud-director and ai-soc-director, while the loop offers them 3, 3, 3 and 1. A uniform map
    # makes "the delegate must hold the capability" non-discriminating: every delegation would resolve to
    # the first agent alphabetically and be permitted to do work it was never offered. The offered menu is
    # the only honest answer to "what can this agent do".
    mission_agents: list[str] = []
    for _step in steps:
        _a = str(_step.get("agent") or "").strip()
        if _a and _a not in mission_agents:
            mission_agents.append(_a)
    for _a in (plan.get("agents") or []):
        _a = str(_a or "").strip()
        if _a and _a not in mission_agents:
            mission_agents.append(_a)

    mission_capabilities: dict = {}
    try:
        from gds_api.reasoning.tool_definitions import get_tool_names

        for _agent_id in mission_agents:
            try:
                mission_capabilities[_agent_id] = set(get_tool_names(_agent_id))
            except Exception as _exc:  # noqa: BLE001 - one agent's map must not stop the mission
                logger.warning("A3: no capability map for %s: %s" % (_agent_id, _exc))
    except Exception as _exc:  # noqa: BLE001
        logger.warning("A3: capability map unavailable: %s" % _exc)
    
    if parallel and len(steps) > 1:
        # PARALLEL execution
        logger.info("Running %d agents in parallel" % len(steps))
        tasks = []
        for step in steps[:max_agents_parallel]:
            agent_context = dict(context)
            agent_context["mission_id"] = mission_id
            agent_context["mission_goal"] = goal
            tasks.append(_governed_agent_result(
                step.get("agent", ""), step.get("goal", goal), agent_context, mission_capabilities
            ))
        
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                agent_results.append({
                    "agent_id": steps[i].get("agent", "?"), "success": False,
                    "error": str(result), "tool_calls": [], "summary": "Agent failed"
                })
            else:
                agent_results.append(result)
                # FEATURE 3: Store findings in shared context
                if result.get("success") and result.get("summary"):
                    _store_shared_finding(mission_pid, result.get("agent_id", "?"), result.get("summary", ""))
    elif AGENT_RUNNER_AVAILABLE:
        # SEQUENTIAL execution with IPC
        logger.info("Running %d agents sequentially (with IPC)" % len(steps))
        for step in steps:
            agent_id = step.get("agent", "")
            agent_goal = step.get("goal", goal)
            agent_context = dict(context)
            agent_context["mission_id"] = mission_id
            agent_context["mission_goal"] = goal
            
            # FEATURE 3: Inject shared findings from previous agents
            shared_findings = _get_shared_findings(mission_pid)
            if shared_findings:
                agent_context["previous_agent_findings"] = shared_findings
            
            # 21 Dec 2026: this branch carried its OWN copy of the execute_task call, so the comment in
            # _governed_agent_result claiming it was "the single place both the parallel and the sequential
            # branch execute an agent" was false - and any change made to one branch silently missed the
            # other. It now calls the same helper, which is what makes the A3 roster reach both paths.
            result = await _governed_agent_result(
                agent_id, agent_goal, agent_context, mission_capabilities
            )
            agent_results.append(result)
            
            # Store this agent's findings in shared context
            if result.get("success") and result.get("summary"):
                _store_shared_finding(mission_pid, agent_id, result.get("summary", ""))
            
            with _MISSIONS_LOCK:
                _MISSIONS[mission_id]["agent_results"] = [
                    {
                        "agent_id": ar.get("agent_id", "?"),
                        "success": ar.get("success", False),
                        "pid": ar.get("pid", "?"),
                        "kernel_managed": ar.get("kernel_managed", False),
                        "iterations": ar.get("iterations", 0),
                        "tool_calls": len(ar.get("tool_calls", [])),
                        "duration_ms": ar.get("duration_ms", 0),
                        "summary": str(ar.get("summary", ""))[:500],
                        "error": ar.get("error")
                    }
                    for ar in agent_results
                ]
    
    # Step 3.5: A3 delegation pass.
    #
    # An agent that reported it cannot finish its own objective may ask another agent for help.
    # The request must be a STRUCTURED intent on the result - {"needs_capability", "task", "why"} -
    # never prose that this code interprets. A3 already shipped one bug where a substring match read
    # "not reachable" as reachable; inferring intent from a summary sentence would be the same mistake
    # with a larger blast radius.
    #
    # Delegation is bounded to the agents in THIS mission, gated by the A3 rules (no self, no cycles,
    # depth cap, the delegate must actually hold the capability), and every refusal is recorded. If no
    # agent emits an intent, or capabilities cannot be resolved, this step does nothing and the mission
    # proceeds exactly as it did before. It is wrapped because a wiring fault must never fail a mission.
    delegation_record = None
    try:
        from gds_api.autonomy.mission_wiring import plan_delegations, run_delegation_pass

        # The SAME map the agents were offered, not a second one built from a different source. That is
        # the whole reason it is built before Step 3.
        capabilities = mission_capabilities

        if capabilities:
            deleg_plan = plan_delegations(
                agent_results,
                capabilities,
                chain=tuple(mission_agents),
                correlation_id=mission_id,
            )
            if deleg_plan.requests:
                from gds_api.reasoning.bridge import reasoning_bridge

                async def _delegate(agent_id, task, ctx):
                    return await reasoning_bridge.execute_task(
                        agent_id, task, ctx,
                        tenant_id=context.get("tenant_id"), user_id=context.get("user_id"),
                    )

                deleg_results, ledger = await run_delegation_pass(
                    deleg_plan, _delegate, dict(context, mission_id=mission_id),
                )
                for deleg in deleg_results:
                    if deleg.succeeded and deleg.summary:
                        _store_shared_finding(mission_pid, deleg.request.to_agent, deleg.summary)
                delegation_record = {
                    "plan": deleg_plan.as_record(),
                    "ledger": ledger,
                    "results": [r.as_record() for r in deleg_results],
                }
                logger.info("A3 delegation: %d permitted, %d refused" % (
                    len(deleg_plan.requests), len(deleg_plan.refusals)))
            else:
                delegation_record = {"plan": deleg_plan.as_record()}
    except Exception as exc:
        logger.warning("A3 delegation pass skipped: %s" % exc)

    # Step 4: Aggregate
    with _MISSIONS_LOCK:
        _MISSIONS[mission_id]["status"] = "aggregating"
    
    unified_report = await _aggregate_results(goal, agent_results, plan.get("aggregator", "ai-chief-ciso"), model,
                                               tenant_id=context.get("tenant_id"), mission_id=mission_id)
    
    duration_ms = int((time.time() - start_time) * 1000)
    total_tool_calls = sum(len(ar.get("tool_calls", [])) for ar in agent_results)
    successful_agents = sum(1 for ar in agent_results if ar.get("success"))
    
    result = {
        "mission_id": mission_id,
        "goal": goal,
        "plan": plan,
        "delegation": delegation_record,
        "agent_results": [
            {
                "agent_id": ar.get("agent_id", "?"),
                "success": ar.get("success", False),
                "pid": ar.get("pid", "?"),
                "kernel_managed": ar.get("kernel_managed", False),
                "iterations": ar.get("iterations", 0),
                "tool_calls": len(ar.get("tool_calls", [])),
                "duration_ms": ar.get("duration_ms", 0),
                "summary": str(ar.get("summary", ""))[:500],
                "error": ar.get("error"),
                "delegation_intent": ar.get("delegation_intent"),
            }
            for ar in agent_results
        ],
        "unified_report": unified_report,
        "duration_ms": duration_ms,
        # 19 Nov 2026: this reported KERNEL_AVAILABLE, i.e. "the kernel module is importable", as
        # though the mission had run through the kernel. Every agent now runs through the governed
        # loop, so the mission reports kernel-managed only when an agent actually was.
        "kernel_managed": any(
            ar.get("kernel_managed") for ar in (agent_results or [])
        ),
        "mission_pid": mission_pid,
        "total_tool_calls": total_tool_calls,
        "successful_agents": successful_agents,
        "total_agents": len(agent_results),
        "status": "completed",
        "completed_at": datetime.now().isoformat(),
    }
    
    # Update in-memory registry
    with _MISSIONS_LOCK:
        _MISSIONS[mission_id].update(result)
        _MISSIONS[mission_id]["status"] = "completed"
    
    # FEATURE 4: Persist to PostgreSQL
    _persist_mission(result)
    
    logger.info("Mission %s complete: %d agents, %d tool calls, %dms" % (mission_id, successful_agents, total_tool_calls, duration_ms))
    return result

# ═══════════════════════════════════════════════════════════
# FEATURE 2: Async mission execution
# ═══════════════════════════════════════════════════════════
async def start_mission_async(goal: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Start a mission in background, return mission_id immediately."""
    mission_id = "mission-%s" % uuid.uuid4().hex[:12]
    
    with _MISSIONS_LOCK:
        _MISSIONS[mission_id] = {
            "mission_id": mission_id,
            "goal": goal,
            "status": "queued",
            "started_at": time.time(),
            "agent_results": [],
        }
    
    # Persist initial state
    _persist_mission({
        "mission_id": mission_id,
        "goal": goal,
        "status": "running",
        "plan": {},
        "agent_results": [],
        "unified_report": "",
        "mission_pid": "",
        "total_tool_calls": 0,
        "successful_agents": 0,
        "total_agents": 0,
        "duration_ms": 0,
        "kernel_managed": False,
    })
    
    # Start background task
    async def _run():
        try:
            await execute_mission(goal, context, mission_id=mission_id)
        except Exception as e:
            logger.error("Async mission %s failed: %s" % (mission_id, e))
            with _MISSIONS_LOCK:
                _MISSIONS[mission_id]["status"] = "failed"
                _MISSIONS[mission_id]["error"] = str(e)
            _persist_mission({
                "mission_id": mission_id,
                "goal": goal,
                "status": "failed",
                "plan": {},
                "agent_results": [],
                "unified_report": "Mission failed: %s" % str(e),
                "mission_pid": "",
                "total_tool_calls": 0,
                "successful_agents": 0,
                "total_agents": 0,
                "duration_ms": 0,
                "kernel_managed": False,
            })
    
    asyncio.create_task(_run())
    
    logger.info("Async mission %s queued" % mission_id)
    return {
        "mission_id": mission_id,
        "status": "running",
        "goal": goal,
        "message": "Mission started. Poll GET /bridge/mission/%s for status." % mission_id
    }

def get_mission_status(mission_id: str) -> Dict[str, Any]:
    """Get mission status — checks in-memory first, then PostgreSQL."""
    # Check in-memory
    with _MISSIONS_LOCK:
        if mission_id in _MISSIONS:
            m = _MISSIONS[mission_id]
            return {
                "mission_id": mission_id,
                "status": m.get("status", "unknown"),
                "goal": m.get("goal", ""),
                "agent_results": m.get("agent_results", []),
                "unified_report": m.get("unified_report", ""),
                "duration_ms": m.get("duration_ms", 0),
                "total_tool_calls": m.get("total_tool_calls", 0),
                "successful_agents": m.get("successful_agents", 0),
                "total_agents": m.get("total_agents", 0),
                "kernel_managed": m.get("kernel_managed", False),
                "mission_pid": m.get("mission_pid", ""),
                "source": "memory"
            }
    
    # Check PostgreSQL
    db_result = _load_mission_from_db(mission_id)
    if db_result:
        # 19 Nov 2026: missions live in process memory, so a deploy restart kills an in-flight one.
        # Its row still said "running" and the status endpoint repeated that indefinitely, telling
        # the caller work was progressing when no worker existed. A mission claiming to be active
        # but untouched for 15 minutes is now reported as interrupted, with the reason.
        status_value = db_result.get("status", "unknown")
        last_seen = None
        for key in ("updated_at", "completed_at", "started_at", "created_at"):
            if db_result.get(key):
                last_seen = db_result.get(key)
                break
        age_seconds = None
        if last_seen is not None:
            try:
                parsed = last_seen if isinstance(last_seen, datetime) else datetime.fromisoformat(
                    str(last_seen).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=UTC)
                age_seconds = (datetime.now(UTC) - parsed).total_seconds()
            except (TypeError, ValueError):
                age_seconds = None
        interrupted = (
            str(status_value) in {"running", "planning", "queued", "executing", "starting"}
            and age_seconds is not None
            and age_seconds > 900
        )
        if interrupted:
            status_value = "interrupted"
        result = {
            "mission_id": mission_id,
            "status": status_value,
            "goal": db_result.get("goal", ""),
            "agent_results": db_result.get("agent_results", []),
            "unified_report": db_result.get("unified_report", ""),
            "duration_ms": db_result.get("duration_ms", 0),
            "total_tool_calls": db_result.get("total_tool_calls", 0),
            "successful_agents": db_result.get("successful_agents", 0),
            "total_agents": db_result.get("total_agents", 0),
            "kernel_managed": db_result.get("kernel_managed", False),
            "mission_pid": db_result.get("mission_pid", ""),
            "source": "postgresql"
        }
        if age_seconds is not None:
            result["seconds_since_update"] = int(age_seconds)
        if interrupted:
            result["detail"] = (
                "no worker is advancing this mission: its last recorded update was "
                f"{int(age_seconds // 60)} minutes ago. Missions run in process memory, so an API "
                "restart (for example a deploy) interrupts one mid-flight."
            )
        return result
    
    return {"mission_id": mission_id, "status": "not_found"}

# ═══════════════════════════════════════════════════════════
# Result aggregation
# ═══════════════════════════════════════════════════════════
async def _aggregate_results(goal, agent_results, aggregator_agent, model="gpt-4.1",
                          tenant_id: Any = None, mission_id: Any = None) -> str:
    """GPT-4.1 synthesizes all agent results into a unified report."""
    agent_summaries = []
    for ar in agent_results:
        agent_summaries.append("Agent: %s [%s]\nTools used: %d\nSummary: %s" % (
            ar.get("agent_id", "?"),
            "SUCCESS" if ar.get("success") else "FAILED",
            len(ar.get("tool_calls", [])),
            str(ar.get("summary", "No summary"))[:500]
        ))
    
    context_text = "\n\n---\n\n".join(agent_summaries)

    # Grounding: read real counts so the aggregator is told the truth up front.
    try:
        from gds_api.reasoning.grounding import ground_truth
        truth = ground_truth()
        truth_text = truth.describe()
    except Exception as _e:
        truth = None
        truth_text = "UNAVAILABLE (%s)" % _e

    
    synthesis_prompt = """You are the GDS OS Mission Aggregator. Multiple AI security agents completed tasks. Synthesize their findings into a unified security report.

MISSION GOAL: %s

AGENT RESULTS:
%s

Create a concise but comprehensive security report:
1. Executive Summary (2-3 sentences)
2. Key Findings (bullet points with severity)
3. Risk Assessment (overall risk level + trending)
4. Recommended Actions (prioritized list)

AUTHORITATIVE PLATFORM COUNTS (read from the live database at this moment; these override anything an agent summary claims):\n%s\n\nIf an agent summary contradicts these counts, the database wins and you must say so. Never state a finding count that is not in the authoritative values.\n\nFormat as clean text, no markdown headers.""" % (goal, context_text, truth_text)
    
    try:
        import openai
        from dotenv import load_dotenv
        load_dotenv("/opt/.env")
        client = openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        _call_started = time.perf_counter()
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": synthesis_prompt},
                {"role": "user", "content": "Generate the unified security report now."}
            ],
            temperature=0.2,
            max_tokens=2000
        )
        await record_llm_cost(
            tenant_id=tenant_id,
            mission_id=mission_id,
            model=model,
            usage=getattr(response, "usage", None),
            latency_ms=(time.perf_counter() - _call_started) * 1000,
            call_site="reasoning/mission_orchestrator.aggregate",
        )
        _report = response.choices[0].message.content or "No report generated"
        try:
            if truth is not None:
                from gds_api.reasoning.grounding import apply_grounding
                return apply_grounding(_report, truth)
        except Exception as _e:
            logger.error("Grounding check failed: %s" % _e)
        return _report
    except Exception as e:
        logger.error("Aggregation failed: %s" % e)
        return "Mission Report (Fallback)\n\n" + "\n\n".join(agent_summaries)

# ═══════════════════════════════════════════════════════════
# Entry points
# ═══════════════════════════════════════════════════════════
async def run_mission(goal: str, context: Optional[Dict[str, Any]] = None, async_mode: bool = False) -> Dict[str, Any]:
    """Entry point — sync or async mode."""
    if async_mode:
        return await start_mission_async(goal, context)
    return await execute_mission(goal, context)
