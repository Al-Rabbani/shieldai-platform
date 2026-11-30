# GDS OS Risk Analysis Methodology

Version: 1.0
Owner: Sidique Jeleel, Global Digital Security
Effective: 2026-11-30
Review cadence: every 6 months, or on material change to the estate
Framework: nis2 Art.21.2.a.2 (defined risk analysis methodology), Art.21.1.b (risk register), Art.21.1.d (periodic review)

## Purpose

This document states how GDS OS turns raw scanner output into a ranked risk position. It describes what the
platform already computes, so that a reader can audit the method against the code rather than take the
resulting score on trust. Where the method is weak, this document says so.

## 1. Inputs

Risk is derived only from measurements the platform performs itself:

- vulnerability findings (scanner output: trivy, semgrep, nuclei, cloud posture checks)
- exploitability intelligence (EPSS probability, CISA KEV membership)
- asset context (internet exposure, business criticality, data classification)
- identity and access state (CIEM findings, privilege, key age)
- supplier and concentration data (the supplier register)

No finding is created from a template, a demo value or a random number generator. A control that cannot be
measured is recorded as not tested rather than assumed to pass.

## 2. Scoring a single finding

1. Severity normalisation. Every scanner's native severity maps to one of critical, high, medium, low.
   Where a scanner disagrees with itself, the higher severity is kept and the disagreement recorded.
2. Exploitability. A finding carries EPSS and KEV status where the feed provides them. KEV membership
   dominates: a listed vulnerability is treated as exploited regardless of its CVSS score.
3. Reachability. A finding on an internet-facing asset scores above an identical finding on an internal one.
   A finding that no code path reaches is downgraded, and the reason is recorded.
4. Business criticality. The owning asset's criticality multiplies the impact. An asset that holds customer
   data or generates revenue weighs more than a build artefact.
5. Deduplication. The same fact reported by several scanners is counted once, keyed on the finding identity
   rather than the scanner, so tool count does not inflate the score.

## 3. Aggregation

Findings roll up into a single 0-100 position with a letter grade. Aggregation weights severity and
exploitability, and is capped rather than summed, so a large volume of low findings cannot mask a critical one.
The score records its own trend and delta so a movement can be explained after the fact.

## 4. Risk acceptance

A risk may be accepted, never silently dropped. An acceptance records the finding, the rationale, the
accepting owner and an expiry. Expired acceptances return the finding to the open population automatically.

## 5. Register and review

The open finding population, the supplier register and the compliance register together form the risk
register. The compliance register is re-assessed daily by a scheduled job, and each run appends a history row
so that the review cadence is provable rather than asserted.

Review is performed on a defined cadence and recorded with a timestamp and an owner. A control with no
measurement is not a pass: it is reported as not tested, and the reason is stated.

## 6. Known limitations

- The method scores what the platform can observe. Assets outside its discovery scope are absent from the
  score, so the position is a floor rather than a ceiling on real risk.
- Business criticality depends on the asset owner classifying the asset. An unclassified asset defaults to
  standard, which may understate its impact.
- EPSS and KEV describe exploitation likelihood in the wild, not whether this estate is targeted.
