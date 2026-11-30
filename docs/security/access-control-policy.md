# GDS OS Access Control Policy

Version: 1.0
Owner: Sidique Jeleel, Global Digital Security
Effective: 2026-11-30
Review cadence: every 6 months, or on any change to the role model, the authentication scheme or the tenant model
Authority: this document states the access rules; the platform enforces them. Every rule below names the mechanism
that enforces it and the measurement that proves it, because an access rule that is only written down is not a
control.

## 1. Scope and applicability

Applies to every principal that can reach GDS OS: human users, machine principals, API keys, service tokens, agent
identities and the container services that carry them. It covers access to the API, the database, the host, the
object store and the audit record.

Access decisions are made on three things together: the principal (who), the tenant the principal belongs to
(whose data), and the action requested (what). A principal that satisfies two of the three is refused.

## 2. Roles and permissions

- Roles are defined in the `roles` table with an explicit permission list. There is no implicit permission: a route
  requires a named permission and a role must hold it.
- Every active account holds exactly one role (`users.role_id`). An account with no role cannot authenticate and
  is a defect, not a default.
- Roles are tenant-scoped. The same role name in two tenants is two independent definitions, and a permission
  granted in one tenant confers nothing in the other.
- Least privilege: a role holds only the permissions its work needs. The wildcard is confined to two
  administrative roles, `platform_owner` (the owner) and `admin`, and the collector fails if any other role
  holds one.
- A role may deliberately grant nothing. The reserved assessment principal runs under `assessment_runner`,
  whose empty permission list is what confines it to the governed tool gateway rather than to any RBAC right.
  That is permitted while no active principal holds such a role; an active account that can authenticate and
  do nothing is a defect and is reported as one.
- Read and write are separate permissions (`findings:read` versus `findings:write`). Destructive capability is
  additionally gated by the approval mechanism, not by the permission alone.

## 3. Granting access

No access is granted by editing a table by hand. The process is:

1. **Request.** The principal is created with a named owner and a stated purpose. Machine principals are created
   for a named service, never for a person's convenience.
2. **Role assignment.** A role is assigned at creation time. There is no account that exists without one.
3. **Approval where risk requires it.** Any action the platform classifies as high or critical risk, and any tool
   capability marked as requiring approval, raises an approval request. It executes only when an approver with the
   required role has approved it. Approvals are recorded in `approvals` with requester, decider and decision time.
4. **Credential issuance.** API keys are issued through the admin route, stored only as a hash, shown once, and
   recorded in `audit_events` as `admin.api_key.issued`.
5. **Recording.** The grant is visible in the audit trail. A grant that left no audit row did not happen.

## 4. Privileged access

- The owner role holds the wildcard and is limited to the owner's own account. It is not issued to agents.
- Agents act through the governed capability gateway under a named agent principal. They do not hold the owner
  role and cannot approve their own requests.
- Database access for the application runs as the `gds` role, which is explicitly not a superuser, so row-level
  security applies to the application's own queries. Superuser access is used only for maintenance and is not
  available to the API process.
- Host access is by SSH key or the root credential held in the secret vault. There is one administrative key on
  the host and it is named for the migration agent, not for a person; this is recorded as a limitation below.
- Break-glass access is time-boxed and audited (`auth.mfa.break_glass_window`).

## 5. Authentication

- Passwords are stored only as bcrypt hashes. No account holds a recoverable credential.
- MFA is required for every role marked `requires_mfa`, which today is every role. An active account whose role
  requires MFA and which has not enrolled is a defect and is reported as one.
- Sessions carry an expiry, are stored server-side, and can be revoked. Refresh tokens are single-use and rotate.
- Cookies are `Secure`, `HttpOnly` and `SameSite=lax` in production.

## 6. Review and revocation

- **Periodic review.** A formal access review runs at least every 90 days: every standing access is re-justified as
  retain or revoke, and the outcome is recorded with the reviewer and the date.
- **Revocation.** Removing access is immediate and evidenced: `admin.api_key.revoked` in the audit trail, sessions
  revoked, and the account deactivated rather than deleted so the audit history survives.
- **Retired accounts hold no credential.** Deactivating an account is not enough on its own: the password hash is
  replaced with an unusable marker and every key it held is revoked. An inactive account that still holds a working
  hash is a finding.
- **Leavers.** On leaving, access is revoked the same day. On a role change, the old role is removed before the new
  one is added, so no account accumulates permissions.

## 7. Enforcement measured

The collector behind this policy measures the live state each run and fails on any gap:

- active accounts with no role
- roles with an empty permission list
- active accounts whose role requires MFA but which have not enrolled
- roles other than the two administrative roles (`platform_owner`, `admin`) holding a wildcard permission
- an active account whose role grants no permission at all
- no completed access review within 365 days

It also reports, without failing on it, the permission count of every `platform_owner` role across tenants, because
divergent definitions of the same role name are how privilege silently grows.

## 8. Limitations

- **No grantor column on `users`.** The grant date and the grantor of a role assignment are not stored on the
  account row. The evidence of who granted what is the audit trail and the approval record, not a per-account
  grantor field. Closing that would need a schema change; it is not claimed here.
- **API keys carry no expiry column.** `api_keys` records issuance, last use and revocation, but no expiry date.
  Every key in the platform today is revoked, so nothing long-lived exists; the absence of expiry remains a real
  weakness for future keys and is stated rather than glossed.
- **One approver.** The owner is the only approver. There is no second approver for privileged grants.
- **Two roles hold a wildcard.** Least privilege is enforced for every other role; `platform_owner` and `admin`
  are the documented exceptions. `admin` has no active holder today, so the wildcard it carries is latent, not
  exercised. Neither role is issued to an agent.
