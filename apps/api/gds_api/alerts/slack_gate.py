"""Whether an alert reaches Slack, decided by a pure function and then applied to the channel list.

components/settings/SlackAlertSettingsCard.jsx has promised since it was written that "new alerts use it
immediately". Until this module existed nothing read a filter at all: fire_alert() dispatched to every
configured channel and check_alerts.py did the same, so an operator could set "Critical only" and still
receive every low finding.

FOUR THINGS THIS REFUSES TO DO:

  * drop an alert because nobody configured a filter. No row means the platform default (deliver
    everything), not the card's displayed defaults. Applying min_severity='high' to a tenant who never
    opened the settings page would silently lose every medium alert - a filter nobody set.
  * drop an alert whose category it cannot classify. An entity_type outside the known nouns is delivered
    with the reason recorded: a filter that cannot tell what an alert is must not decide it is unwanted.
  * treat an unranked severity as low. An unknown severity is delivered and said out loud.
  * deliver to Slack when the tenant switched Slack off, while leaving email and pager duty alone. The
    switch is about the Slack channel, not about whether the estate should alert at all.

The pure function is `evaluate_slack_delivery`; `apply_to_channels` and `apply_to_channels_sync` are the
two thin wiring points, for the async engine and the sync cron job respectively.
"""

from __future__ import annotations

from dataclasses import dataclass

# Highest first. min_severity='high' delivers critical and high: an alert is delivered when its rank is at
# or above the threshold's rank.
SEVERITY_RANK = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}
MIN_SEVERITIES = ("critical", "high", "medium", "low")

CATEGORY_FINDINGS = "findings"
CATEGORY_INCIDENTS = "incidents"
CATEGORY_RISK_LIMITS = "risk_limits"
CATEGORIES = (CATEGORY_FINDINGS, CATEGORY_INCIDENTS, CATEGORY_RISK_LIMITS)

# entity_type is free text (String(100)) set by whoever wrote the rule, so the category is resolved by the
# noun it contains, and anything unrecognised is delivered rather than filtered.
_RISK_LIMIT_TYPES = frozenset(
    {
        "risk_limit",
        "risk_limits",
        "department_risk",
        "risk_score",
        "risk_scores",
        "posture_score",
        "risk_snapshot",
        "risk_register",
        "risk_acceptance",
    }
)

TOGGLE_BY_CATEGORY = {
    CATEGORY_FINDINGS: "notify_findings",
    CATEGORY_INCIDENTS: "notify_incidents",
    CATEGORY_RISK_LIMITS: "notify_risk_limits",
}

VERDICTS = (
    "no_settings",       # nobody configured a filter: deliver everything
    "no_slack_channel",  # Slack is not one of the channels for this alert
    "disabled",          # the tenant switched Slack alerts off
    "below_severity",    # the alert is quieter than the configured minimum
    "category_off",      # the category toggle is off
    "unclassified",      # delivered, but the entity_type matched no known category
    "unranked_severity",  # delivered, but the severity is not one this gate can rank
    "deliver",
)

SETTINGS_SQL = (
    "SELECT is_enabled, min_severity, notify_findings, notify_incidents, notify_risk_limits "
    "FROM slack_alert_settings WHERE tenant_id = :tenant"
)


@dataclass(frozen=True)
class SlackDecision:
    verdict: str
    reason: str
    deliver: bool
    category: str | None = None
    severity: str | None = None
    min_severity: str | None = None

    def channels_without_slack(self, channels: list) -> list:
        return [c for c in channels if _channel_type(c) != "slack"]


def _channel_type(channel) -> str:
    if isinstance(channel, str):
        return channel.lower()
    if isinstance(channel, dict):
        return str(channel.get("type") or channel.get("channel") or "").lower()
    return ""


def category_for(entity_type: str | None) -> str | None:
    """Map a rule's entity_type onto the card's three toggles, or None when it is not a known noun."""
    if not entity_type:
        return None
    value = str(entity_type).strip().lower()
    if "incident" in value:
        return CATEGORY_INCIDENTS
    if "finding" in value or value in {"vulnerability", "vulnerabilities", "vuln", "vulns"}:
        return CATEGORY_FINDINGS
    if value in _RISK_LIMIT_TYPES:
        return CATEGORY_RISK_LIMITS
    return None


def evaluate_slack_delivery(settings: dict | None, alert: dict) -> SlackDecision:
    """Decide whether this alert reaches Slack. Pure: no database, no network."""
    category = category_for(alert.get("entity_type"))
    severity = str(alert.get("severity") or "").strip().lower() or None

    if not settings:
        return SlackDecision(
            verdict="no_settings",
            reason="No Slack alert filter is configured for this tenant, so every alert is delivered.",
            deliver=True,
            category=category,
            severity=severity,
        )
    if settings.get("is_enabled") is False:
        return SlackDecision(
            verdict="disabled",
            reason="Slack alerts are switched off in settings.",
            deliver=False,
            category=category,
            severity=severity,
            min_severity=settings.get("min_severity"),
        )

    min_severity = str(settings.get("min_severity") or "high").strip().lower()
    if category is None:
        return SlackDecision(
            verdict="unclassified",
            reason=(
                f"The alert's entity type {alert.get('entity_type')!r} matches no alert category, so it is "
                "delivered rather than filtered by a rule that cannot classify it."
            ),
            deliver=True,
            category=None,
            severity=severity,
            min_severity=min_severity,
        )

    toggle = TOGGLE_BY_CATEGORY[category]
    if settings.get(toggle) is False:
        return SlackDecision(
            verdict="category_off",
            reason=f"The {category} category is switched off in settings.",
            deliver=False,
            category=category,
            severity=severity,
            min_severity=min_severity,
        )

    rank = SEVERITY_RANK.get(severity or "")
    threshold = SEVERITY_RANK.get(min_severity)
    if rank is None or threshold is None:
        return SlackDecision(
            verdict="unranked_severity",
            reason=(
                f"Severity {severity!r} cannot be ranked against {min_severity!r}, so the alert is "
                "delivered rather than dropped."
            ),
            deliver=True,
            category=category,
            severity=severity,
            min_severity=min_severity,
        )
    if rank < threshold:
        return SlackDecision(
            verdict="below_severity",
            reason=f"A {severity} alert is quieter than the configured minimum of {min_severity}.",
            deliver=False,
            category=category,
            severity=severity,
            min_severity=min_severity,
        )
    return SlackDecision(
        verdict="deliver",
        reason=f"A {severity} {category} alert is at or above the configured minimum of {min_severity}.",
        deliver=True,
        category=category,
        severity=severity,
        min_severity=min_severity,
    )


async def load_settings(db, tenant) -> dict | None:
    """Read this tenant's filter on an async session (the API and engine path)."""
    from sqlalchemy import text

    row = (await db.execute(text(SETTINGS_SQL), {"tenant": str(tenant)})).mappings().first()
    return dict(row) if row else None


def load_settings_sync(conn, tenant) -> dict | None:
    """Read this tenant's filter on a sync connection (check_alerts.py's cron path)."""
    from sqlalchemy import text

    row = conn.execute(text(SETTINGS_SQL), {"tenant": str(tenant)}).mappings().first()
    return dict(row) if row else None


async def apply_to_channels(db, tenant, channels: list, alert: dict) -> tuple[list, SlackDecision]:
    """Return the channels this alert may use, with Slack removed when the filter excludes it."""
    if "slack" not in [_channel_type(c) for c in channels]:
        return list(channels), SlackDecision(
            verdict="no_slack_channel",
            reason="Slack is not one of this alert's channels.",
            deliver=False,
            category=category_for(alert.get("entity_type")),
            severity=alert.get("severity"),
        )
    decision = evaluate_slack_delivery(await load_settings(db, tenant), alert)
    return (list(channels) if decision.deliver else decision.channels_without_slack(channels)), decision


def apply_to_channels_sync(conn, tenant, channels: list, alert: dict) -> tuple[list, SlackDecision]:
    if "slack" not in [_channel_type(c) for c in channels]:
        return list(channels), SlackDecision(
            verdict="no_slack_channel",
            reason="Slack is not one of this alert's channels.",
            deliver=False,
            category=category_for(alert.get("entity_type")),
            severity=alert.get("severity"),
        )
    decision = evaluate_slack_delivery(load_settings_sync(conn, tenant), alert)
    return (list(channels) if decision.deliver else decision.channels_without_slack(channels)), decision
