import { base44 } from "@/api/base44Client";

/**
 * The SLA hours the SERVER would apply, not a second opinion.
 *
 * MEASURED 22 Dec 2026. This module read `SlaTarget`, an entity with no table, so every load fell through to
 * the defaults below and the server's own clock (gds_api/pentest/triage.py over org_settings) was never
 * consulted. The two disagreed: low was 336h here against 720h on the server, info was given 720h here when
 * the server deliberately sets NO deadline for it, and a tenant who set 8h critical in settings still saw 24h
 * in every countdown.
 *
 * Now it reads GET /sla/targets, which is built from the same constants the server clocks findings with.
 * The placeholders below are only what a component sees before that call answers; tests/test_sla_targets.py
 * fails if they ever disagree with the server's SLA_DEFAULTS_HOURS.
 */
export const DEFAULT_SLA_HOURS = { critical: 24, high: 72, medium: 168, low: 720 };
export const SLA_SEVERITIES = ["critical", "high", "medium", "low", "info"];
// Severities the server does not clock. A countdown for one of these would be an invention.
export const NO_DEADLINE_SEVERITIES = ["info", "informational"];

let hours = { ...DEFAULT_SLA_HOURS };
let noDeadline = new Set(NO_DEADLINE_SEVERITIES);
const listeners = new Set();
let pending = null;

export function slaHours() {
  return hours;
}

export function hasDeadline(severity) {
  return !noDeadline.has(String(severity || "").toLowerCase());
}

export function subscribeSlaHours(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function resetSlaTargetsCache() {
  pending = null;
}

/** Read the server's answer once per session; every subscriber is told the same numbers. */
export function loadSlaTargets() {
  if (!pending) {
    pending = base44.functions
      .invoke("slaTargets", {})
      .then((response) => applyServerTargets(response?.data))
      .catch(() => hours);
  }
  return pending;
}

/** Exported so a test can feed the route's own answer in without a network. */
export function applyServerTargets(answer) {
  if (!answer || !answer.hours) return hours;
  const next = {};
  Object.entries(answer.hours).forEach(([severity, value]) => {
    const numeric = Number(value);
    if (Number.isFinite(numeric) && numeric > 0) next[severity] = numeric;
  });
  hours = { ...next };
  noDeadline = new Set((answer.no_deadline || NO_DEADLINE_SEVERITIES).map((s) => String(s).toLowerCase()));
  listeners.forEach((listener) => listener(hours));
  return hours;
}

export function formatSlaHours(value) {
  const numeric = Number(value);
  if (!Number.isFinite(numeric) || numeric <= 0) return "—";
  if (numeric < 24) return `${numeric}h`;
  const days = numeric / 24;
  return `${numeric}h · ${Number.isInteger(days) ? days : days.toFixed(1)}d`;
}
