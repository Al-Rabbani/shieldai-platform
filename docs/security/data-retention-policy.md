# Data Retention and Deletion Policy

**Owner:** Sidique Jeleel, Global Digital Security · **Version:** 1.0 · **Status:** platform default schedule, management approval pending · **Last reviewed:** 30 November 2026 · **Next review:** 30 May 2027

## Why this document exists

ISO 27001 8.10 asks that information be deleted when it is no longer required. Before this policy the platform held no
retention rule anywhere and nothing measured deletion, so any claim that expired data was being removed was
unevidenced. A retention rule is now a row in `retention_rules` with a window, a data class, the reason for that number
and an authorising basis, and every enforcement run is recorded in `retention_runs`.

## Honest status

The windows below are the **platform's own default schedule**. They are enforced and measured, and the register says so.
The `approval_status` column on every rule reads `platform_default`, which records plainly that the management body has
not signed this schedule. Nothing in this document or in the register claims otherwise. When it is approved, each rule
moves to `management_approved` and the control's observed data will show it.

## The schedule

| Data | Table and column | Window | Class | Why that number |
|---|---|---|---|---|
| Session records | `user_sessions.expires_at` | 30 days past expiry | personal | A session row past expiry grants nothing but still holds a session identifier and the address it came from. Thirty days is long enough to investigate a recent login complaint. |
| Operator notifications | `notifications.created_at` | 365 days | operational | An open notification is closed by its subject being resolved. Once closed and a year old it has no operational value. |
| Provider probe history | `supplier_health_probes.checked_at` | 180 days | operational | Daily probes of nine providers. Half a year answers "was it down when" without unbounded growth. |
| Advisory snapshots | `threat_intel_advisories.fetched_at` | 365 days | intel | Refetched from upstream; anything older is superseded by a fresh copy. |
| Assessment history | `compliance_assessment_history.assessed_at` | 400 days | evidence | A full year plus the comparison window a regression review needs. |
| Cloud finding transitions | `cloud_finding_status_history.created_at` | 730 days | evidence | Two annual audit cycles of before-and-after. The finding itself is kept; only its transition log expires. |
| Audit trail | `audit_events.created_at` | 1095 days | evidence | Evidence of processing. The last data that may be deleted, so it is declared rather than exempted: an exempt table is an unmeasured promise. |

## How it is enforced

`scripts/ops/enforce_retention.py` runs nightly at 04:20 and deletes only rows past a declared window. It refuses to
touch a table that is not named by an approved, active rule; it validates every table and column against
`information_schema` before building a statement; and it records per-rule overdue counts, deletions, remaining overdue
rows and errors in `retention_runs`. `--dry-run` counts without deleting.

## What this policy does not do

- It does not decide whether the windows are the right ones. That is a management judgement and is recorded as pending.
- It does not delete anything the platform cannot prove is past its window. A rule that cannot be evaluated is recorded
  as an error and the control fails, rather than being skipped quietly.
- It does not cover data held by suppliers (Resend, Backblaze, GitHub, Base44). Their retention is governed by their
  terms, which are tracked in the supplier register, not here.
- It does not cover backups. A deleted row survives in a backup until that backup expires; the backup schedule and its
  own retention are covered by the backup and recovery controls.

## Review

Reviewed every six months, and whenever a new table holding personal or evidence data is added. A new table is
classified by `scripts/ops/classify_data.py` and must either appear here with a window or be recorded as deliberately
retained without one.
