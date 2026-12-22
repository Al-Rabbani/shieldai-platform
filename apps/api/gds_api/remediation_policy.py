"""Whether auto-remediation may act on an asset type, decided by a pure function.

The settings page offers eleven switches and calls them auto-remediation. For a control that lets software
change the estate without a person asking, the only defensible default is OFF, and that is what this gate does:

  * no policy row          -> DISABLED (not_configured), because absence is not consent
  * a row with false       -> DISABLED
  * an unknown asset type  -> DISABLED (asset_type_unknown), because a policy that cannot be matched to the
                              thing in front of it is not an authorisation for it
  * a row with true        -> ENABLED

The gate is pure so the decision can be tested without a database, and every verdict carries a reason that is
recorded by the caller. `apply` is the only part that reads PostgreSQL.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text

# The eleven types pages/settings/AutoRemediationPage.jsx offers, mirrored from the CHECK in m154. Kept here so
# the gate and the schema cannot drift apart silently.
ASSET_TYPES = (
    "compute", "container", "serverless", "database", "storage", "ai_model",
    "api", "repository", "vm", "cloud", "domain",
)

VERDICTS = ("enabled", "disabled", "not_configured", "asset_type_unknown")


@dataclass(frozen=True)
class PolicyDecision:
    verdict: str
    allowed: bool
    asset_type: str | None
    reason: str

    def as_dict(self) -> dict:
        return {"verdict": self.verdict, "allowed": self.allowed,
                "asset_type": self.asset_type, "reason": self.reason}


def normalise_asset_type(asset_type: str | None) -> str | None:
    """Lower, stripped, and only if it is one of the types a policy can name. Never guesses a nearest match."""
    if not asset_type:
        return None
    value = str(asset_type).strip().lower()
    return value if value in ASSET_TYPES else None


def evaluate_auto_remediation(policies, asset_type: str | None) -> PolicyDecision:
    """Decide from policy rows already read. `policies` is an iterable of dicts with asset_type and is_enabled."""
    key = normalise_asset_type(asset_type)
    if key is None:
        return PolicyDecision(
            verdict="asset_type_unknown",
            allowed=False,
            asset_type=None,
            reason=(f"asset_type {asset_type!r} is not one of the eleven types a policy can name, so no policy "
                    "can authorise automatic remediation of it"),
        )
    for row in policies or ():
        if str(row.get("asset_type") or "").strip().lower() != key:
            continue
        if row.get("is_enabled") is True:
            return PolicyDecision("enabled", True, key,
                                  f"{key} is explicitly enabled for automatic remediation")
        return PolicyDecision("disabled", False, key, f"{key} has a policy and it is switched off")
    return PolicyDecision(
        verdict="not_configured",
        allowed=False,
        asset_type=key,
        reason=(f"no auto-remediation policy exists for {key}; absence is not consent, so nothing acts on it "
                "without a person asking"),
    )


_POLICY_SQL = """
SELECT asset_type, is_enabled FROM auto_remediation_policies WHERE tenant_id = :tenant
"""


async def decide_for_tenant(db, tenant_id, asset_type: str | None) -> PolicyDecision:
    """Read the tenant's policies and decide. A read that fails is not a licence to act: it raises, and the
    caller records the failure rather than treating it as enabled."""
    rows = (
        await db.execute(text(_POLICY_SQL), {"tenant": str(tenant_id)})
    ).mappings().all()
    return evaluate_auto_remediation(rows, asset_type)


def decide_from_connection(conn, tenant_id, asset_type: str | None) -> PolicyDecision:
    """The same decision for a synchronous connection (the cron jobs)."""
    rows = conn.execute(text(_POLICY_SQL), {"tenant": str(tenant_id)}).mappings().all()
    return evaluate_auto_remediation(rows, asset_type)
