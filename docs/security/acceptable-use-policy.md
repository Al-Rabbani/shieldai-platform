# GDS OS Acceptable Use Policy

Version: 1.0
Owner: Sidique Jeleel, Global Digital Security
Effective: 2026-11-30
Review cadence: every 6 months, or on any change to the estate, the credential model or the tooling in use
Applies to: every human and machine principal with access to GDS OS, its host, its data or its credentials

## 1. Scope

This policy defines what may and may not be done with GDS OS assets: the host, the containers, the database, the
object store, the audit record, the credentials, the API and the data the platform holds on behalf of Global
Digital Security and its customers. It applies to the owner as operator and to any principal onboarded later.

Where this policy and a customer contract disagree, the stricter applies.

## 2. Acceptable use of assets

Assets are used for the security purpose they were provisioned for, and for nothing else:

- The production host runs the platform. It is not a development box, a file share, a mining rig or a place to
  test unrelated software.
- A component is installed only when a versioned deployment step installs it. Software installed by hand on the
  host is drift, and the configuration drift check reports it.
- Scanners and offensive tools may be run only against assets the platform is authorised to test. Every target
  must exist in `authorized_targets` with an owner and an authorisation reference; a scan against an
  unauthorised target is prohibited regardless of who requests it.
- Data held by the platform is used only for the purpose it was collected for. Customer data is not copied to a
  laptop, a chat window or a third-party service.
- Backups go to the encrypted off-host store. A second copy of the database on the same disk is not a backup and
  is prohibited because it doubles the exposure without adding recoverability.

## 3. Prohibited use

- Storing production data, credentials or customer records in a repository, a ticket, a prompt to a third-party
  model, or a document that is not the designated store for it.
- Sharing credentials, including the root password, the LUKS passphrase, API keys and tenant tokens, in any
  channel that is not the secret vault.
- Running the platform's offensive capability against a system Global Digital Security does not own or has no
  written authorisation to test. This is a hard prohibition, not a risk to be accepted.
- Disabling a security control to make a test or a deployment pass. A control that blocks a release is reporting
  a real defect.
- Bypassing the approval gate, the capability allow-list or the tenant binding, including by calling a backend
  route directly with a credential that skips the gate.
- Using the platform's AI features to process data the applicable data classification rules forbid sending to a
  model provider.

## 4. Credentials and secrets

- Secrets live in the vault (`/opt/.env` at mode 600, or the platform secret store). They are never written to a
  document, a log line, an error message or a commit.
- Every credential is unique to its purpose. The root password is not reused for a database, and an API key is not
  reused across tenants.
- A credential that may have been exposed is rotated, not monitored. Rotation is recorded.
- The platform's own leak detection reports a secret pattern found in scanned content as an alert; an alert is
  acted on, not muted.

## 5. Artificial intelligence and third-party tools

- A model provider is a supplier. Data sent to it leaves the estate and is governed by the data classification
  rules and the supplier register.
- Agent output is not authority. An agent may propose an action; the approval gate decides whether it runs, and a
  destructive action requires a named human approval.
- Prompts and model responses are treated as untrusted input. A model instruction cannot authorise an action, grant
  access or widen scope.
- A third-party integration is used only through its registered connector with the minimum scopes it needs.

## 6. Monitoring and privacy

- Activity on the platform is logged: authentication, authorisation decisions, capability executions, approvals,
  evidence uploads and administrative changes. This is a security record, not performance monitoring.
- The audit record is append-only in intent: rows are not edited to change history, and a correction is a new row.
- The owner, as the only user, is the subject of these logs as well as their reader. Logs are retained under the
  log retention control and are not sold, shared or used for any purpose other than security and compliance.
- Personal data encountered in findings (a leaked credential, a breached email) is handled under the data
  classification rules and is not reproduced outside the platform.

## 7. Reporting and sanctions

- A suspected incident, a lost credential or a policy breach is reported immediately through the incident process
  defined in `docs/ops/nis2-incident-reporting.md`, which also carries the statutory clocks.
- Concealing a breach is itself a breach. A late honest report is better than a clean-looking record.
- For the owner as sole operator, the sanction for a breach is procedural: the control that failed is repaired,
  the register records the failure, and the corrective action is tracked to closure. There is no HR process to
  invoke, and this document does not pretend there is one.
- For a future employee or contractor, a breach of section 3 is grounds for removal of access and termination of
  the engagement.

## 8. Limitations

- **One person.** The separation between the person who may authorise an action and the person who performs it does
  not exist today. Every prohibition above is therefore enforced technically where possible (the approval gate, the
  authorised-target list, the capability allow-list) and by discipline where it cannot be.
- **No endpoint management.** This policy governs the platform, not the operator's laptop. There is no device
  management, disk encryption attestation or mobile device policy for the machine that holds an SSH key.
- **Acknowledgement is recorded, not collected.** The platform records that this policy exists and is in force. It
  cannot evidence that a human read it, and does not claim to.
