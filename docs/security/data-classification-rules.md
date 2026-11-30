# Data classification rules

Version: 1.0
Owner: Sidique Jeleel
Effective: 2026-11-30
Framework: nist_csf ID.AM-07, iso27001 8.11 / 8.12

## Why this exists

Masking, leakage prevention and retention all depend on knowing which data is sensitive. The platform held 117
tables and no classification, so any claim about protecting "sensitive data" was unanchored. This rule set gives
every table a class and records which signals produced it, so the class can be argued with.

## Classes, highest wins

1. **restricted** - credential material or personal data. Signals: a column or table name matching `password`,
   `secret`, `token`, `api_key`, `private_key`, `session`, `email`, `phone`, `address`, `dob`, `ssn`, `mfa`.
   A leak here is an incident, not a nuisance.
2. **regulated** - records that exist because a regulation requires them and that carry statutory retention:
   `audit`, `evidence`, `consent`, `breach`, `compliance`, `retention`, `legal_hold`, `chain_of_custody`.
3. **confidential** - security state whose disclosure would help an attacker: `finding`, `incident`, `vulnerab`,
   `asset`, `cloud`, `supplier`, `risk`, `threat`, `intel`, `attack`, `credential`.
4. **internal** - operational records with no personal or security-sensitive content: `mission`, `agent`,
   `workflow`, `config`, `registry`, `metric`, `telemetry`.
5. **unclassified** - no rule matched. Recorded as unclassified rather than being quietly called internal,
   because an unclassified table is an unmeasured one and should be visible.

## Limitations

- Classification is derived from names and columns, not from a human reading the data. A table whose name is
  innocuous but whose content is personal will be understated, which is why `unclassified` is a visible class and
  why the collector reports how many tables landed there.
- It says what the data IS, not who may read it. Access control is measured separately.
- Row counts are a snapshot at classification time, not a live figure.
