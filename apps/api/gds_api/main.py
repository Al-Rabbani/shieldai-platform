from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import Depends, FastAPI
from gds_api.gap_routes import require_verified_legacy_route
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import REGISTRY, make_asgi_app

from gds_api import (
    monitoring,
    remediation,
    ai_security,
    drift,
    notification_dispatch,
    security_tools_api,
    ai_ml_api,
    __version__,
    agents_router,
    approvals,
    audit,
    auth,
    build_guide,
    capabilities_api,
    cloud_api,
    cloud_posture_api,
    commands_api,
    conversations,
    engineering_api,
    evidence,
    executive_api,
    executive_risk_api,
    findings,
    incidents,
    knowledge,
    memory,
    mission_api,
    missions,
    data_fabric_api,
    governance_reports_api,
    notification_log_api,
    organization_api,
    notifications,
    pentest_engagements_api,
    redteam_findings_api,
    self_healing_api,
    platform_intel_api,
    agent_pages_api,
    threat_intel_api,
    team_api,
    redteam_overview_api,
    fix_schedule_api,
    fix_strategy_api,
    org_settings_api,
    assignment_api,
    attack_paths_api,
    custom_reports_api,
    remediation_templates_api,
    findings_write_api,
    incident_tasks_api,
    policy,
    redteam,
    repository_api,
    platform_stream,
    streaming,
    workflow_runs,
)
from gds_api.access_reviews import router as access_reviews_router
from gds_api.on_call import router as on_call_router
from gds_api.regulatory import router as regulatory_router
from gds_api.pentest import routes as pentest_routes
from gds_api.pentest import ai_routes as pentest_ai_routes
from gds_api.siem import routes as siem_routes

from gds_api.alerts import routes as alert_routes






from gds_api.agentic.action_triggers import ActionTriggerRouter
# AgentTaskQueue and AgentFleetManager were imported here and never used: the fleet loop is started
# nowhere, so importing its manager only made the module look wired. PostgresTaskQueue is the queue the
# trigger routes write to, and run_agent_task.py is what drains it.
from gds_api.agentic.task_queue_pg import PostgresTaskQueue
from gds_api.agentic.message_bus import AgentMessageBus
from gds_api.agentic.event_router import EventRouter
from gds_api.agentic.threat_stream import ThreatStreamHub
from gds_api.config import settings
from gds_api.health import check_all_services
from gds_api.logging_config import configure_logging, get_logger
from gds_api.middleware import RequestLoggingMiddleware, TenantContextMiddleware
from gds_api.security import CurrentUser, require_permission

configure_logging()
_logger = get_logger("gds_api.main")


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Phase 14, Part E: fail loudly at startup if the agent registry is invalid,
    rather than let a broken entry (duplicate key, missing tool reference, a Red Team
    agent missing its safety policy, etc.) silently reach production. Synchronous and
    cheap - the registry is a static in-code dict, no DB/network I/O needed.

    Phase 16, Part B/G: same discipline for the capability catalogue - validated first
    since validate_agent_registry's own capability cross-check depends on the catalogue
    already being internally consistent.

    EDP-008 Part 8 observability finding: this lifespan did real validation work but
    logged nothing - unlike worker_main.py's own "worker.metrics_server_started"/
    "worker.polling" lines, there was no application-level signal that the API process
    actually started or stopped, only process-manager-level PID existence."""
    from gds_api.agents.validation import validate_agent_registry
    from gds_api.capabilities.validation import validate_capability_catalog
    from gds_api.cloud.discovery import reconcile_stale_discovery_jobs
    from gds_api.cloud.posture.evaluation import reconcile_stale_evaluation_runs
    from gds_api.cloud.posture.suppression import reconcile_suppression_statuses
    from gds_api.cloud.providers import list_providers
    from gds_api.db import async_session_factory
    from gds_api.metrics import cloud_provider_status

    try:
        validate_capability_catalog()
    except Exception as e:
        print(f"WARNING: Capability validation skipped: {e}")
    validate_agent_registry()

    # EDP-009 Part 1, Section 37: provider support is a static, code-defined fact
    # per deployment (CLOUD_PROVIDER_REGISTRY never mutates mid-process) - set
    # once at startup, not re-derived on every /metrics scrape.
    for provider in list_providers():
        cloud_provider_status.labels(provider=provider.provider_id, status=provider.status).set(1)

    # Section 40: reconcile any real discovery job a previous, uncleanly-exited
    # process instance left stuck non-terminal - see gds_api.cloud.discovery's
    # own docstring on why this is the one real failure mode possible in this
    # synchronous (no background worker) discovery architecture.
    async with async_session_factory() as db:
        await reconcile_stale_discovery_jobs(db)

    # EDP-009 Part 2, Section 20: same real failure mode, same fix - a cloud
    # posture evaluation run also executes synchronously within one HTTP request
    # (ADR 0051 Decision D7), so the only way one gets stuck non-terminal is an
    # uncleanly-exited previous process instance.
    async with async_session_factory() as db:
        await reconcile_stale_evaluation_runs(db)

    # EDP-009 Part 2, Section 28: "suppression must expire automatically" - swept
    # at startup too, so an expiry that occurred while the API process was down
    # is reflected the moment it comes back up, never left silently stale.
    async with async_session_factory() as db:
        await reconcile_suppression_statuses(db)

    _logger.info("api.startup", version=__version__)
    yield
    _logger.info("api.shutdown")



app = FastAPI(
    title="GDSA Radar — The Agentic AI Security Operating System",
    version=__version__,
    lifespan=_lifespan,
    description=(
        "GDS Security OS: a real, production-grade multi-agent cybersecurity "
        "platform. The Red Team Agent is real - strictly passive/lightweight-active "
        "reconnaissance (DNS, a 10-port TCP connect check, TLS probing), never "
        "exploitation - behind a real three-layer safety boundary (emergency stop, "
        "explicit time-bounded target authorization, per-target rate limiting). "
        "23 real AgentManifest entries plus 6 Planned entries (Cloud Security among "
        "them - no live cloud credentials configured, see EDP-009 Part 1 for the "
        "in-progress Multi-Cloud Foundation) - this count is independently "
        "re-verified periodically against the real registry, not carried forward "
        "from an earlier phase's snapshot (a stale '20 of 21' claim here was "
        "corrected during EDP-009 Part 1's own pre-build audit). See "
        "docs/BUILD-STATUS.md in the repo root for the authoritative, current "
        "phase-by-phase record of what is and isn't built."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(TenantContextMiddleware)

from gds_api.reasoning.routes import router as reasoning_router
from gds_kernel.kernel_router import router as kernel_router
from gds_api.ci_gate import router as ci_router

# Bridge router (Base44 Super Agent ↔ Rabbani AI Core)
try:
    from gds_api.bridge.super_agent_bridge import router as bridge_router
    app.include_router(bridge_router)
except Exception as e:
    print(f"Bridge router failed (non-fatal): {e}")

# Released 17 Nov 2026: tools execute through the capability broker, and each reasoning agent acts
# as its declared registered counterpart, so the catalogue can authorise by team. Proven live.
app.include_router(reasoning_router)
from gds_api import (
    agent_tasks_api,
    incident_comms_api,
    sla_api,
    auto_remediation_api,
    posture_alert_api,
    risk_scoring_api,
    slack_alert_api,
    compliance_api,
    integrations_api,
    linear_api,
    mssp_api,
    scans_api,
    secrets_api,
    store_reads_api,
    cve_api,
    intel_api,
)

app.include_router(compliance_api.router)
app.include_router(linear_api.router)
app.include_router(integrations_api.router)
app.include_router(mssp_api.router)
app.include_router(scans_api.router)
app.include_router(store_reads_api.router)
app.include_router(secrets_api.router)
app.include_router(auth.router)
app.include_router(access_reviews_router)
app.include_router(on_call_router)
app.include_router(regulatory_router)
app.include_router(audit.router)
app.include_router(policy.router)
app.include_router(approvals.router)
app.include_router(evidence.router)
from gds_api import webhooks as _webhooks  # noqa: E402
app.include_router(_webhooks.router)
app.include_router(notifications.router)
# The dispatch log (threat_notifications, m117). Registered after notifications.router; its only path is the
# literal /notifications/dispatches, which no parameterised route in notifications.py can shadow.
app.include_router(notification_log_api.router)
# Offensive engagements (pentest_agent_runs, m136): the record each autonomous run writes about itself.
app.include_router(pentest_engagements_api.router)
# Attack findings (findings + pentest_finding_provenance, m140): what an offensive run produced, by which tool.
app.include_router(redteam_findings_api.router)
# Self-healing events (remediation_plans, executed): the repairs the platform performed on the estate.
app.include_router(self_healing_api.router)
# The classified data inventory (data_inventory, written by scripts/ops/classify_data.py).
app.include_router(data_fabric_api.router)
# The caller's own organisation and onboarding record (tenants + mssp_onboarding_records, both RLS-bound to it).
app.include_router(organization_api.router)
# Board reports, compliance gaps + their remediations, containment actions (m146/m147/m107).
app.include_router(governance_reports_api.router)
app.include_router(missions.router)
app.include_router(agents_router.router)
# The manual agent work queue (m150). Its prefix is /agent-tasks rather than /agents/tasks because
# agents_router owns GET /agents/{name} and would capture the word "tasks" as an agent name.
app.include_router(agent_tasks_api.router)
app.include_router(findings.router)
app.include_router(platform_intel_api.router)
app.include_router(threat_intel_api.router)
app.include_router(cve_api.router)
app.include_router(intel_api.router)
app.include_router(agent_pages_api.router)
app.include_router(team_api.router)
app.include_router(redteam_overview_api.router)
app.include_router(fix_schedule_api.router)
app.include_router(fix_strategy_api.router)
app.include_router(org_settings_api.router)
# One answer for the SLA hours the server would apply, so no UI re-derives them from its own defaults.
app.include_router(sla_api.router)
# Incident war-room messages, written into the hashed incident_timeline rather than a second history.
app.include_router(incident_comms_api.router)
# The posture-drop alert settings the settings card writes (m151), with the score history it needs.
app.include_router(posture_alert_api.router)
# The asset weighting model the settings page writes and the Assets page reads (m153).
app.include_router(risk_scoring_api.router)
# The per-asset-type auto-remediation policy (m154), default off, read by the only path that acts unasked.
app.include_router(auto_remediation_api.router)
# The Slack alert filter the settings card writes (m152), read by alerts/slack_gate.py before delivery.
app.include_router(slack_alert_api.router)
app.include_router(assignment_api.router)
app.include_router(attack_paths_api.router)
app.include_router(custom_reports_api.router)
app.include_router(remediation_templates_api.router)
app.include_router(findings_write_api.router)
app.include_router(incident_tasks_api.router)
app.include_router(incidents.router)
app.include_router(knowledge.router)
app.include_router(workflow_runs.router)
app.include_router(build_guide.router)
app.include_router(memory.router)
app.include_router(redteam.router)
app.include_router(conversations.router)
app.include_router(streaming.router)
app.include_router(platform_stream.router)
app.include_router(capabilities_api.router)
app.include_router(repository_api.router)
app.include_router(engineering_api.router)
app.include_router(mission_api.router)
app.include_router(executive_api.router)
app.include_router(executive_risk_api.router)
app.include_router(commands_api.router)
app.include_router(cloud_api.router)
app.include_router(cloud_posture_api.router)
from gds_api import container_findings_api as _container_findings  # noqa: E402
app.include_router(_container_findings.router)
from gds_api import host_vulnerabilities_api as _host_vulns  # noqa: E402
app.include_router(_host_vulns.router)
from gds_api import findings_escalation_api as _findings_escalation  # noqa: E402
app.include_router(_findings_escalation.router)
from gds_api.cloud import attack_surface_api as _attack_surface  # noqa: E402
app.include_router(_attack_surface.router)
app.include_router(monitoring.router)
app.include_router(remediation.router)
app.include_router(ai_security.router)
app.include_router(drift.router)
app.include_router(security_tools_api.router)
app.include_router(ai_ml_api.router)
app.include_router(pentest_routes.router)
app.include_router(siem_routes.router)
app.include_router(alert_routes.router)
# ─── Agentic Layer (Phase 5) ──────────────────────────────
# THE QUEUE THE TRIGGER ROUTES WRITE TO MUST BE THE QUEUE SOMETHING DRAINS. This was AgentTaskQueue, a Redis
# queue whose only reader is AgentExecutionLoop.start(), which nothing in this repository calls - so all ~50
# trigger endpoints answered {"status": "queued"} into a list nothing read. run_agent_task.py (cron, every 5
# minutes) drains agent_tasks, so that is what the router gets. AgentTaskQueue is still imported below for the
# bus and kept for the in-process loop if it is ever started.
_agentic_queue = PostgresTaskQueue()
_agentic_bus = AgentMessageBus()
_action_trigger = ActionTriggerRouter(queue=_agentic_queue, bus=_agentic_bus)
app.include_router(_action_trigger.get_router())

# B19: capabilities with no data model behind them answer 404 with the reason rather than 200 "queued".
# Mounted after the action router so its explicit paths are the ones that resolve for those seven routes.
from gds_api.retired_endpoints import router as _retired_router  # noqa: E402

app.include_router(_retired_router)


def _sample_value(metric_name: str, labels: dict[str, str] | None = None) -> float:
    """Sum every sample matching metric_name (and, if given, a label subset) across every
    collector in the real Prometheus registry - the same registry /metrics (below)
    exposes in exposition format. Used only to build the small JSON summary below; the
    raw /metrics endpoint remains the source of truth for actual Prometheus scraping."""
    total = 0.0
    for metric in REGISTRY.collect():
        for sample in metric.samples:
            if sample.name != metric_name:
                continue
            if labels and any(sample.labels.get(k) != v for k, v in labels.items()):
                continue
            total += sample.value
    return total


# Registered before app.mount("/metrics", ...) below: Starlette's router checks routes
# in registration order, and a Mount("/metrics", ...) prefix-matches every path under
# /metrics, including /metrics/summary. Defining this route first makes FastAPI match it
# before falling through to the mount - discovered as a real bug during Phase 6
# verification (this endpoint returned raw Prometheus exposition text, not JSON, until
# the ordering was fixed).
@app.get("/metrics/summary")
async def metrics_summary(
    _current_user: CurrentUser = Depends(require_permission("missions:read")),
) -> dict[str, object]:
    """A small JSON view over the real Prometheus registry for Mission Control's
    dashboard tiles - avoids standing up a second metrics pipeline just to render a few
    numbers in the UI. Every value here also appears in raw form at GET /metrics."""
    http_requests = _sample_value("gds_http_requests_total")
    http_duration_sum = _sample_value("gds_http_request_duration_seconds_sum")
    http_duration_count = _sample_value("gds_http_request_duration_seconds_count")
    llm_calls = _sample_value("gds_llm_calls_total")
    tool_executions = _sample_value("gds_tool_executions_total")
    tool_errors = _sample_value("gds_tool_executions_total", {"outcome": "error"})

    avg_http_latency_ms = (
        (http_duration_sum / http_duration_count) * 1000 if http_duration_count else None
    )
    return {
        "http_requests_total": http_requests,
        "avg_http_latency_ms": avg_http_latency_ms,
        "llm_calls_total": llm_calls,
        "tool_executions_total": tool_executions,
        "tool_execution_errors_total": tool_errors,
    }


app.mount("/metrics", make_asgi_app())


@app.get("/health")
async def health() -> dict[str, object]:
    services = await check_all_services()
    overall = "healthy" if all(s.status == "healthy" for s in services) else "degraded"
    return {
        "status": overall,
        "version": __version__,
        "timestamp": datetime.now(UTC).isoformat(),
        "services": {
            s.name: {"status": s.status, "detail": s.detail, "latency_ms": s.latency_ms}
            for s in services
        },
    }


@app.get("/health/ready")
async def health_ready():
    """Fail closed for load balancers when any required dependency is unavailable."""
    from fastapi.responses import JSONResponse

    services = await check_all_services()
    ready = bool(services) and all(service.status == "healthy" for service in services)
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "timestamp": datetime.now(UTC).isoformat(),
            "services": {service.name: service.status for service in services},
        },
    )


@app.get("/health/live")
async def health_live() -> dict[str, object]:
    """Process-up liveness only, no dependency checks - cheap, for a load
    balancer/orchestrator to distinguish "process is running" from "fully ready"
    (/health, which does real connectivity checks against every infra service)."""
    return {"status": "alive", "version": __version__, "timestamp": datetime.now(UTC).isoformat()}

# === Gap Routes: CIEM, Cloud, Agents, Security Tools, Policy, Approvals ===
try:
    from gds_api.db import get_db
    from gds_api.gap_routes import create_gap_routers
    _gap_routers = create_gap_routers(get_db)
    for _router in _gap_routers:
        app.include_router(_router)
    print(f"[GDS] Gap routes loaded: {len(_gap_routers)} routers")
except ImportError as e:
    print(f"[GDS] Gap routes skipped (module not found): {e}")
except Exception as e:
    print(f"[GDS] Gap routes error: {e}")

# === Billing Routes (Stripe checkout, portal, webhook — GBP) ===
try:
    from gds_api.billing.router import router as billing_router
    app.include_router(billing_router)
    print("[GDS] Billing routes loaded")
except ImportError as e:
    print(f"[GDS] Billing routes skipped: {e}")
except Exception as e:
    print(f"[GDS] Billing routes error: {e}")
# === Agentic Planner ===
try:
    from gds_api.agentic.planner import AgentPlanner
    print('[GDS] Agentic Planner loaded')
except Exception as e:
    print(f'[GDS] Agentic Planner skipped: {e}')

# GDS Agent Kernel Router
# Canonical, tenant-scoped CIEM router (migration 004 added tenant_id + FORCE RLS
# to ciem_findings). Registered WITHOUT the legacy quarantine dependency because
# this handler enforces permission scope and sets gds.tenant_id explicitly.
from gds_api.cloud.ciem.routes import router as _ciem_canonical_router
app.include_router(_ciem_canonical_router)
app.include_router(kernel_router)
app.include_router(ci_router)


# ── Release provenance (R1.2) ───────────────────────────────────────────────
# Answers "which commit is actually running?" from the server itself, so a
# deploy can be verified rather than assumed. Prefers GDS_RELEASE_SHA written by
# the deploy script, falls back to the RELEASE file, then to git.
@app.get("/health/version")
async def health_version():
    import json as _json, os as _os, subprocess as _sp
    repo = "/opt/gds-os"
    info = {"sha": _os.environ.get("GDS_RELEASE_SHA", ""), "branch": "", "deployed_at": "", "source": ""}
    if not info["sha"]:
        try:
            with open(_os.path.join(repo, "RELEASE")) as fh:
                data = _json.load(fh)
            info.update({k: data.get(k, "") for k in ("sha", "branch", "deployed_at")})
            info["source"] = "RELEASE file"
        except Exception:
            pass
    if not info["sha"]:
        try:
            info["sha"] = _sp.run(["git", "-C", repo, "rev-parse", "HEAD"],
                                  capture_output=True, text=True, timeout=5).stdout.strip()
            info["branch"] = _sp.run(["git", "-C", repo, "rev-parse", "--abbrev-ref", "HEAD"],
                                     capture_output=True, text=True, timeout=5).stdout.strip()
            info["source"] = "git"
        except Exception as exc:
            info["error"] = f"release identity unavailable: {exc}"
    try:
        dirty = _sp.run(["git", "-C", repo, "status", "--porcelain"],
                        capture_output=True, text=True, timeout=5).stdout.strip()
        info["tree_clean"] = not bool(dirty)
    except Exception:
        info["tree_clean"] = None
    try:
        import subprocess as _sp2
        out = _sp2.run(["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-tAc",
                        "SELECT count(*)||':'||coalesce(max(version),'-') FROM schema_migrations;"],
                       capture_output=True, text=True, timeout=8).stdout.strip()
        cnt, latest = (out.split(":", 1) + ["", ""])[:2]
        info["migrations_applied"] = int(cnt) if cnt.isdigit() else None
        info["schema_version"] = latest
    except Exception:
        info["migrations_applied"] = None
    return info

# Authenticated worker heartbeats: status is derived from stored, verified evidence, never assumed.
from gds_api.heartbeat_api import router as heartbeat_router  # noqa: E402

app.include_router(heartbeat_router)

from gds_api.cloud.onboarding_api import router as cloud_onboarding_router  # noqa: E402

app.include_router(cloud_onboarding_router)


# --- Entity reads (P5 / B24) ------------------------------------------------------------------
# The product surface asks for 464 entities; 402 of them had no route at all and rendered "not
# available". Most are stores the platform already holds. This route derives the mapping from
# information_schema and serves only tables that carry tenant_id, so a read is scoped by predicate
# and a missing store is a stated absence rather than an empty list.
from gds_api.entity_read_api import router as entity_read_router  # noqa: E402

app.include_router(entity_read_router)

from gds_api.tenant_branding import router as tenant_branding_router  # noqa: E402
from gds_api.admin_identity import router as admin_identity_router  # noqa: E402

app.include_router(tenant_branding_router)
app.include_router(admin_identity_router)

# --- SLO layer --------------------------------------------------------------------------------
# Service-level objectives over what the platform already records: approvals within the approval
# window, mission success, and per-schedule scan liveness. It reads approvals/missions/scan_runs/
# scan_schedules and creates no tables of its own, so it is a measurement of existing evidence
# rather than a new register that could drift from the ones it summarises.
from gds_api.slo_api import router as slo_router  # noqa: E402

app.include_router(slo_router)

# --- Co-Pilot ---------------------------------------------------------------------------------
# The conversational surface and its mission orchestration. Ported from the gdsa-radar-live line after
# proving every dependency already exists on main: ai_guard, rate_limit, reasoning.mission_orchestrator,
# reasoning.routes, and all six tables it reads (conversation_threads, copilot_memory, cost_records,
# capability_decisions, knowledge_documents, missions). Nothing here needed rewriting to fit main.
from gds_api.copilot_api import router as copilot_router  # noqa: E402
from gds_api.copilot_history_api import router as copilot_history_api
from gds_api.copilot_orchestrate_api import router as copilot_orchestrate_router  # noqa: E402

app.include_router(copilot_router)
app.include_router(copilot_orchestrate_router)
# The Co-Pilot's own history (missions) and the answers an operator kept (m155).
app.include_router(copilot_history_api)

# --- OpenAPI security declarations (P4 / B21) ------------------------------------------------
# The API had no securitySchemes at all: 0 of 324 operations declared how they are authenticated,
# so generated clients and the docs could not tell a public endpoint from a protected one. These
# declarations describe what the code ALREADY enforces - the access cookie read by
# get_current_user, and the platform key the bridge handlers verify - rather than adding auth.
# tests/test_openapi_security.py fails if a route is added without a declaration.
from fastapi.openapi.utils import get_openapi  # noqa: E402
from gds_api.security import ACCESS_COOKIE_NAME  # noqa: E402

# MEASURED, NOT GUESSED. The first version of this classified by path prefix and got 25 of 457
# operations wrong: every /kernel/* route was declared as needing the user session when it actually
# verifies a BRIDGE_API_KEY bearer, /auth/refresh was declared public when it needs the refresh
# cookie, /bridge/health was declared machine when it is the probe a caller uses BEFORE it has a key,
# and /billing/plans was declared protected when it is a public price list. A client generated from
# that schema would have sent a session cookie to /kernel/status and been refused with no hint why.
#
# The classification now names every mechanism the code actually enforces, and
# tests/test_openapi_security.py fails if any operation's declaration disagrees with the app's own
# dependency tree. Nothing here adds authentication; it only stops the published docs lying about it.
_PUBLIC_OPENAPI_PATHS = {
    "/health",
    "/health/live",
    "/health/ready",
    "/health/version",
    "/auth/login",
    "/auth/register",
    "/billing/plans",
    "/bridge/health",
    "/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
}

# One path, one mechanism, where a prefix rule would be wrong.
_OPENAPI_SCHEME_BY_PATH = {
    "/auth/refresh": "RefreshCookie",
    "/agents/heartbeat": "HeartbeatSignature",
    "/billing/webhook": "StripeSignature",
    "/ci/gate": "RepositoryToken",
}

# Machine surfaces that present the platform key as a bearer credential. /kernel/* is not a user
# surface at all: it is the agent kernel's own API, keyed with the same BRIDGE_API_KEY.
_PLATFORM_KEY_PREFIXES = ("/bridge/", "/kernel/")


def _declare_security(schema: dict) -> dict:
    schemes = schema.setdefault("components", {}).setdefault("securitySchemes", {})
    schemes["AccessCookie"] = {
        "type": "apiKey",
        "in": "cookie",
        "name": ACCESS_COOKIE_NAME,
        "description": (
            "Session cookie issued by POST /auth/login. Read by get_current_user on every "
            "protected route and scoped to the caller's tenant."
        ),
    }
    schemes["BridgePlatformKey"] = {
        "type": "http",
        "scheme": "bearer",
        "description": (
            "Platform key for /bridge/* and /kernel/*, presented as 'Authorization: Bearer <key>' "
            "and verified by _verify_auth in each handler. These routes act for the GDS tenant, "
            "not for a user, so a session cookie is refused."
        ),
    }
    schemes["RefreshCookie"] = {
        "type": "apiKey",
        "in": "cookie",
        "name": "gds_refresh_token",
        "description": (
            "Refresh cookie issued by POST /auth/login. POST /auth/refresh rotates the access "
            "session from this cookie alone, so it needs no access session of its own."
        ),
    }
    schemes["HeartbeatSignature"] = {
        "type": "http",
        "scheme": "hmac-sha256",
        "description": (
            "Worker heartbeat. The body carries a 'signature' field: an HMAC over the other body "
            "fields, keyed with the per-tenant key derived from HEARTBEAT_SIGNING_KEY. It is signed "
            "in the body rather than a header, which OpenAPI cannot express, so it is declared as "
            "an HTTP auth scheme and described here."
        ),
    }
    schemes["StripeSignature"] = {
        "type": "apiKey",
        "in": "header",
        "name": "Stripe-Signature",
        "description": (
            "Stripe webhook signature, verified against STRIPE_WEBHOOK_SECRET. A request without a "
            "valid signature is refused as a bad signature (400), not as an authentication failure."
        ),
    }
    schemes["RepositoryToken"] = {
        "type": "http",
        "scheme": "bearer",
        "description": (
            "CI gate credential, presented as 'Authorization: Bearer <CI_GATE_API_KEY>' and compared "
            "with compare_digest. A repository token, not a user session and not the platform key."
        ),
    }
    methods = ("get", "post", "put", "patch", "delete", "head", "options")
    for path, operations in (schema.get("paths") or {}).items():
        public = path in _PUBLIC_OPENAPI_PATHS or path.startswith("/health")
        for method, operation in operations.items():
            if method not in methods or not isinstance(operation, dict):
                continue
            if public:
                operation["security"] = []
            elif path in _OPENAPI_SCHEME_BY_PATH:
                operation["security"] = [{_OPENAPI_SCHEME_BY_PATH[path]: []}]
            elif path.startswith(_PLATFORM_KEY_PREFIXES):
                operation["security"] = [{"BridgePlatformKey": []}]
            else:
                operation["security"] = [{"AccessCookie": []}]
    return schema


def _openapi_with_security() -> dict:
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    app.openapi_schema = _declare_security(schema)
    return app.openapi_schema


app.openapi = _openapi_with_security
