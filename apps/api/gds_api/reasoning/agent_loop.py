"""The Core LLM Reasoning Loop — GDS OS Agentic Engine.

Agents use OpenAI GPT-4.1 function calling to decide which tools to use
and in what order. No pre-programmed routing — agents REASON.
"""
import os, sys, json, asyncio, time, logging
from typing import Optional
from dataclasses import dataclass, field
from datetime import datetime

logger = logging.getLogger("gds.reasoning")

try:
    from openai import AsyncOpenAI
except ImportError:
    logger.error("openai package not installed. Run: pip install openai")
    raise

# Import tool gateway functions directly (this is what the module actually exports)
from gds_api.tool_gateway import execute_tool, list_tools, TOOL_REGISTRY
from gds_api.reasoning.governed_tools import execute_governed_tool
from gds_api.reasoning.prompts import get_agent_prompt, AGENT_REGISTRY
from gds_api.llm_cost import record_llm_cost
from gds_api.reasoning.tool_definitions import get_tool_definitions, get_tool_names
from gds_api.reasoning.kernel_agent_loop import run_kernel_agent
# The A3 delegation request is answered inside this loop, never dispatched as a tool.
from gds_api.autonomy.delegation_tool import DELEGATION_TOOL_NAME


@dataclass
class ToolCall:
    """Record of a single tool call made by the agent."""
    tool_name: str
    arguments: dict
    result: dict
    duration_ms: int
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())


@dataclass 
class AgentResult:
    """Final result of an agent mission."""
    agent_id: str
    goal: str
    success: bool
    summary: str
    tool_calls: list
    iterations: int
    duration_ms: int
    error: Optional[str] = None
    kernel_managed: bool = False
    # A3: the structured delegation intent this run asked for, if any. The shape is exactly what
    # gds_api.autonomy.mission_wiring._intent_of reads - {"needs_capability", "task", "why"} - and it is
    # carried on the result so the mission's delegation pass can gate it AFTER the run, never during it.
    delegation_intent: Optional[dict] = None


# Tool name mapping: OpenAI function name → TOOL_REGISTRY key
TOOL_NAME_MAP = {
    # Declared agent tool name -> real registry tool. Measured 17 Nov 2026: get_findings is the name 19
    # agents are given for reading findings, and no registry key carries it, so every reasoning mission
    # that tried to read a finding failed as CAPABILITY_NOT_MAPPED instead of reading real rows.
    "get_findings": "list_open_findings",
    "security_headers_check": "check_url_security_headers",
    "cisa_kev_check": "check_cisa_kev",
    "osv_check": "search_osv",
    # These already match TOOL_REGISTRY keys directly:
    # nmap_scan, nuclei_scan, semgrep_scan, trivy_scan, nikto_scan,
    # sqlmap_scan, masscan_scan, subfinder_scan, httpx_probe (note: httpx_scan not httpx_probe),
    "httpx_scan": "httpx_probe",
    # Aligned 19 Nov 2026: these reasoning names were offered to the model but resolved
    # to no declared capability, so every call died CAPABILITY_NOT_MAPPED. Each now maps
    # to the registered gateway tool that a real governed capability already declares.
    "osv_check": "search_osv_vulnerabilities",
    "semgrep_scan": "sast_scan",
    "trivy_scan": "container_scan",
    # ffuf_scan, gobuster_scan, wpscan_scan — all match directly
}

# Parameter name mapping: OpenAI tool param name → tool_gateway param name
# Some tools expect "url" instead of "target", or "domain" instead of "target"
PARAM_MAP = {
    "check_url_security_headers": {"target": "url", "target_url": "url"},
    "check_url_headers": {"target": "url", "target_url": "url"},
    "check_domain_security": {"target": "domain", "target_url": "domain"},
    "nmap_scan": {"target": "target"},  # nmap uses "target" — matches
    "nuclei_scan": {"target": "target"},  # nuclei uses "target" — matches
    "httpx_probe": {"target": "target"},
    "subfinder_scan": {"target": "domain"},
    "gobuster_scan": {"target": "url"},
    "ffuf_scan": {"target": "url"},
    "nikto_scan": {"target": "target", "target_url": "target"},
    "wpscan_scan": {"target": "url"},
    "check_cisa_kev": {},  # no params needed
    "search_osv": {"target": "package", "package_name": "package"},
}


class AgenticLoop:
    """The core reasoning engine — agents that THINK, not just execute."""
    
    MAX_ITERATIONS = 10
    MODEL = "gpt-4.1"
    
    def __init__(self, agent_id: str, model: str = None, *, tenant_id=None, user_id=None,
                 mission_id=None, allow_writes: bool = True, delegation_roster=None):
        self.agent_id = agent_id
        # A3: {other_agent_id: [capability, ...]} for the OTHER agents on this mission. Empty means this
        # agent is working alone, in which case request_delegation is not offered at all rather than
        # offered and refused. Built by the orchestrator from get_tool_names(), the same menu the loop
        # offers, so what an agent may ask for and what the gate will permit cannot disagree.
        self.delegation_roster = delegation_roster or {}
        self._intent_recorder = None
        self.model = model or self.MODEL
        # Governed execution context, carried explicitly. The loop cannot invent a tenant, a user or a
        # mission, and without all three the broker refuses the call - which is the correct outcome.
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.mission_id = mission_id
        self.client = AsyncOpenAI(api_key=os.environ.get("OPENAI_API_KEY"))
        self.tool_registry = TOOL_REGISTRY
        self.execute_tool_fn = execute_tool
        self.get_prompt = get_agent_prompt
        # A read-only mission is offered no mutating tool at all, so it cannot write to the estate by choosing one.
        self.allow_writes = allow_writes
        self.get_tools = get_tool_definitions
        self.get_tool_names = get_tool_names
        
        if agent_id not in AGENT_REGISTRY:
            logger.warning(f"Unknown agent: {agent_id}. Using default prompt.")
    
    async def run(self, goal: str, context: dict = None) -> AgentResult:
        """Execute the agent loop: Observe → Reason → Act → Verify → Loop."""
        start_time = time.time()
        tool_calls = []
        
        system_prompt = self.get_prompt(self.agent_id)
        context_str = json.dumps(context or {}, indent=2) if context else "None"
        
        user_message = f"""## GOAL
{goal}

## CONTEXT
{context_str}

## INSTRUCTIONS
Use your available tools to accomplish this goal. Think step by step.
Explain your reasoning before each tool call. After getting results,
analyze them and decide the next step. When done, provide a summary.
"""
        
        if self.delegation_roster:
            user_message += (
                "\n## TEAM\n"
                "Other agents are working this mission with you. If part of this goal needs a capability "
                "you were not offered, call request_delegation with the capability, the task and why. "
                "That records the request for the mission's delegation pass; it does not start the other "
                "agent and you must not wait for an answer. Continue your own work, and say in your "
                "summary what you asked for.\n"
            )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message}
        ]
        
        tools = self.get_tools(self.agent_id)
        if not self.allow_writes:
            from gds_api.reasoning.tool_definitions import read_only_tools
            tools = read_only_tools(tools)
        # Added AFTER the read-only filter on purpose: asking a teammate for help is not a write, so a
        # read-only mission keeps it. The list is copied, never mutated in place, so the shared registry
        # definition cannot accumulate a delegation tool across calls.
        tools = self._with_delegation_tool(tools)
        tool_names = [t["function"]["name"] for t in tools]
        
        logger.info(f"Agent {self.agent_id} starting: {goal[:100]}")
        logger.info(f"Available tools: {tool_names}")
        
        last_error = None
        
        for iteration in range(self.MAX_ITERATIONS):
            logger.info(f"Iteration {iteration + 1}/{self.MAX_ITERATIONS}")
            
            try:
                _call_started = time.perf_counter()
                response = await self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    tools=tools,
                    tool_choice="auto",
                    temperature=0.1,
                    max_tokens=4096,
                )
                # The loop carries the tenant and mission it was given, so every iteration leaves a real cost row.
                # Without this the platform spent tokens it could not account for (measured 23 Nov 2026).
                await record_llm_cost(
                    tenant_id=self.tenant_id,
                    mission_id=self.mission_id,
                    model=self.model,
                    usage=getattr(response, "usage", None),
                    latency_ms=(time.perf_counter() - _call_started) * 1000,
                    call_site="reasoning/agent_loop",
                )
                
                msg = response.choices[0].message
                
                if msg.tool_calls:
                    messages.append({
                        "role": "assistant",
                        "content": msg.content,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.function.name,
                                    "arguments": tc.function.arguments
                                }
                            }
                            for tc in msg.tool_calls
                        ]
                    })
                    
                    for tool_call in msg.tool_calls:
                        tool_name = tool_call.function.name
                        try:
                            args = json.loads(tool_call.function.arguments)
                        except json.JSONDecodeError:
                            args = {}
                        
                        logger.info(f"  Tool: {tool_name}({json.dumps(args)[:200]})")

                        # A3: request_delegation is a REQUEST, not a tool. It is answered here and never
                        # reaches the capability broker, so no capability is spent, no target is touched,
                        # and nothing is delegated. The mission's delegation pass decides afterwards.
                        if self._intent_recorder is not None and tool_name == DELEGATION_TOOL_NAME:
                            receipt = self._intent_recorder.record(args)
                            logger.info("  Delegation intent: recorded=%s", receipt.get("recorded"))
                            messages.append({
                                "role": "tool",
                                "tool_call_id": tool_call.id,
                                "content": json.dumps(receipt)[:4000],
                            })
                            continue
                        
                        tool_start = time.time()
                        try:
                            result = await self._execute_tool(tool_name, args)
                            duration_ms = int((time.time() - tool_start) * 1000)
                            
                            tool_calls.append(ToolCall(
                                tool_name=tool_name, arguments=args,
                                result=result, duration_ms=duration_ms
                            ))
                            
                            logger.info(f"  Result: {json.dumps(result)[:200]}")
                            
                            result_str = json.dumps(result) if isinstance(result, (dict, list)) else str(result)
                            messages.append({
                                "role": "tool",
                                "tool_call_id": tool_call.id,
                                "content": result_str[:4000]
                            })
                            
                        except Exception as e:
                            duration_ms = int((time.time() - tool_start) * 1000)
                            error_result = {"error": str(e), "tool": tool_name}
                            
                            tool_calls.append(ToolCall(
                                tool_name=tool_name, arguments=args,
                                result=error_result, duration_ms=duration_ms
                            ))
                            
                            logger.error(f"  Error: {e}")
                            messages.append({
                                "role": "tool",
                                "tool_call_id": tool_call.id,
                                "content": json.dumps(error_result)
                            })
                    
                    continue
                
                # No tool call → agent is done
                summary = msg.content or "No summary provided."
                total_ms = int((time.time() - start_time) * 1000)
                
                logger.info(f"Done in {iteration + 1} iterations, {total_ms}ms")
                
                return AgentResult(
                    agent_id=self.agent_id, goal=goal, success=True,
                    summary=summary, tool_calls=tool_calls,
                    iterations=iteration + 1, duration_ms=total_ms,
                    delegation_intent=self._delegation_intent(),
                )
                
            except Exception as e:
                last_error = str(e)
                logger.error(f"Iteration {iteration + 1} error: {e}")
                
                if "api_key" in str(e).lower() or "authentication" in str(e).lower():
                    break
                
                messages.append({
                    "role": "system",
                    "content": f"Error: {e}. Try a different approach."
                })
                continue
        
        total_ms = int((time.time() - start_time) * 1000)
        return AgentResult(
            agent_id=self.agent_id, goal=goal, success=False,
            summary=f"Max iterations or error: {last_error}",
            tool_calls=tool_calls, iterations=self.MAX_ITERATIONS,
            duration_ms=total_ms, error=last_error,
            delegation_intent=self._delegation_intent(),
        )
    
    def _with_delegation_tool(self, tools):
        """Offer request_delegation when a teammate is on this mission.

        Returns the list unchanged when the roster is empty or nobody else holds anything, and resets the
        recorder so a reused loop object can never carry one run's intent into the next.
        """
        from gds_api.autonomy.delegation_tool import IntentRecorder, delegation_tool_definition

        self._intent_recorder = None
        if not self.delegation_roster:
            return tools

        definition = delegation_tool_definition(self.delegation_roster)
        if definition is None:
            return tools

        self._intent_recorder = IntentRecorder(self.delegation_roster, self.agent_id)
        return list(tools) + [definition]

    def _delegation_intent(self):
        """The intent this run recorded, in the shape mission_wiring reads. None when it asked for nothing."""
        return self._intent_recorder.intent if self._intent_recorder is not None else None

    async def _execute_tool(self, tool_name: str, args: dict) -> dict:
        """Execute through the capability broker, exactly as the mission engine does.

        Replaced a blanket refusal ("Use the governed workflow executor") that made every reasoning
        mission unable to read a single finding. The broker still decides; this supplies the
        authenticated context, not a bypass.
        """
        # store_finding has its own verified service-scope writer (fail closed without a configured
        # scope) rather than a capability-registry tool, so it is dispatched here instead of the broker.
        if tool_name == "store_finding":
            return await self._store_finding(args)

        # The model speaks the agent-facing names from tool_definitions while the registry speaks its
        # own keys, so both the name and its parameters are translated before governance sees them.
        # Measured: without this the broker was asked for "get_findings" and refused it as unmapped
        # while the real tool list_open_findings sat there unused.
        resolved_name = TOOL_NAME_MAP.get(tool_name, tool_name)
        rename = PARAM_MAP.get(resolved_name) or {}
        resolved_args = {rename.get(k, k): v for k, v in (args or {}).items()}

        return await execute_governed_tool(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            mission_id=self.mission_id,
            agent_id=self.agent_id,
            tool_name=resolved_name,
            args=resolved_args,
            purpose=f"reasoning agent {self.agent_id} called {tool_name}",
        )

    async def _store_finding(self, args: dict) -> dict:
        """Store a security finding through the verified service scope (Phase C).

        Fail closed: no scope, no write. The model payload can never select
        tenant/repository identity."""
        from gds_api.security_scope import (SecurityScopeError,
                                            resolve_service_scope,
                                            service_scope_configured,
                                            store_scoped_finding)
        if not service_scope_configured():
            return {"error": "Finding store requires a configured service security scope (fail closed)"}
        try:
            scope = resolve_service_scope()
            details_raw = args.get("details", {})
            if isinstance(details_raw, dict):
                description = str(details_raw.get("description", json.dumps(details_raw)))[:2000]
            else:
                description = str(details_raw)[:2000]
            return store_scoped_finding({
                "source": str(args.get("scanner", "agent")),
                "title": str(args.get("title", "Untitled")),
                "severity": str(args.get("severity", "info")),
                "target": str(args.get("target", "")),
                "description": description,
                "cve_id": str(args.get("cve_id", "")),
                "remediation": str(args.get("remediation", ""))[:2000],
            }, scope)
        except SecurityScopeError as e:
            return {"error": str(e)}

    async def _get_findings(self, args: dict) -> dict:
        """Retrieve findings through the verified service scope (Phase C).

        Fail closed: no scope, no read."""
        from gds_api.security_scope import (SecurityScopeError,
                                            read_scoped_findings,
                                            resolve_service_scope,
                                            service_scope_configured)
        if not service_scope_configured():
            return {"error": "Finding read requires a configured service security scope (fail closed)"}
        try:
            scope = resolve_service_scope()
            query = {"limit": 50}
            if args.get("target"):
                query["target"] = str(args["target"])
            severity = str(args.get("severity", "") or "").lower()
            if severity:
                query["severity"] = severity
            status = str(args.get("status", "") or "").lower()
            if status and status != "all":
                query["status"] = status
            findings = read_scoped_findings(query, scope)
            return {"findings": findings, "count": len(findings)}
        except SecurityScopeError as e:
            return {"error": str(e)}

    async def _aws_iam_scan(self, args: dict) -> dict:
        """AWS IAM scan using boto3."""
        try:
            import boto3
            AWS_KEY = os.environ.get("AWS_ACCESS_KEY_ID")
            AWS_SECRET = os.environ.get("AWS_SECRET_ACCESS_KEY")
            AWS_REGION = os.environ.get("AWS_REGION", "eu-west-2")
            
            iam = boto3.client('iam', region_name=AWS_REGION,
                              aws_access_key_id=AWS_KEY,
                              aws_secret_access_key=AWS_SECRET)
            
            check_type = args.get("check_type", "all")
            findings = []
            
            if check_type in ("users", "mfa", "all"):
                users = iam.list_users()
                for user in users['Users']:
                    username = user['UserName']
                    mfa = iam.list_mfa_devices(UserName=username)
                    if not mfa['MFADevices']:
                        findings.append({
                            "title": f"No MFA for user {username}",
                            "severity": "high",
                            "target": f"aws:iam:{username}"
                        })
            
            if check_type in ("policy", "all"):
                try:
                    iam.get_account_password_policy()
                except:
                    findings.append({
                        "title": "No IAM password policy set",
                        "severity": "high",
                        "target": "aws:iam:account"
                    })
            
            return {"findings": findings, "count": len(findings)}
        except Exception as e:
            pass  # Memory stats are non-critical
        
            return {"error": str(e)}
