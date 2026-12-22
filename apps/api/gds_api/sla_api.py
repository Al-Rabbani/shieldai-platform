"""The tenant's effective SLA hours, in one place, so the UI and the server cannot disagree.

MEASURED 22 Dec 2026. apps/web/src/lib/slaTargets.js read `SlaTarget`, an entity with no table, and fell
back to its own hardcoded defaults. The server clocks findings from `org_settings`
(gds_api/pentest/triage.py, SLA_DEFAULTS_HOURS). The two disagreed in three ways:

  low    server 720h (30 days)   UI 336h (14 days)   every low countdown was half the real deadline
  info   server NO deadline      UI 720h             the UI invented a deadline the server refuses to set
  tenant server reads the setting UI never did        an operator set 8h critical and the countdowns still
                                                     showed 24h

So this route answers with the numbers the server would actually apply: the tenant's org_settings override
where a column exists, the platform default where it does not, and the severities deliberately not clocked.
The defaults and the no-deadline set are IMPORTED from the module that clocks findings, not copied, so
changing the server's default changes this answer too.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.org_settings_api import hours_override
from gds_api.pentest.triage import NO_DEADLINE_SEVERITIES, SLA_DEFAULTS_HOURS
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/sla", tags=["sla"])

# org_settings carries a column per severity for these three only. A fourth would need a migration, so the
# absence of low is stated here rather than papered over with a column that does not exist.
SETTABLE_SEVERITIES = ("critical", "high", "medium")


def effective_targets(overrides: dict[str, int]) -> dict:
    """Pure: merge a tenant's stored hours over the platform defaults.

    An override is used only when it is a positive number. A stored 0 would otherwise mean "breach
    immediately" for a column the API refuses to write at all (ge=1), so 0 can only be a damaged row and is
    ignored in favour of the default rather than trusted.
    """
    hours: dict[str, int] = {}
    source: dict[str, str] = {}
    for severity, default in SLA_DEFAULTS_HOURS.items():
        stored = overrides.get(severity)
        if isinstance(stored, int) and stored > 0:
            hours[severity] = stored
            source[severity] = "tenant"
        else:
            hours[severity] = default
            source[severity] = "default"
    return {
        "hours": hours,
        "source": source,
        "defaults": dict(SLA_DEFAULTS_HOURS),
        "no_deadline": sorted(NO_DEADLINE_SEVERITIES),
        "settable": list(SETTABLE_SEVERITIES),
        "tenant_override": {s: overrides[s] for s in SETTABLE_SEVERITIES if overrides.get(s)},
    }


@router.get("/targets")
async def sla_targets(
    current_user: CurrentUser = Depends(require_permission("findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """What the server would actually apply for this tenant, per severity."""
    overrides = await hours_override(db, current_user.tenant_id)
    answer = effective_targets(overrides)
    answer["stored"] = bool(answer["tenant_override"])
    answer["basis"] = (
        "org_settings is the only store the finding clock reads. low has no column, so it is always the "
        "platform default; info is deliberately not clocked and carries no deadline at all."
    )
    return answer
