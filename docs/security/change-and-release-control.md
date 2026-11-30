# Change and release control

**Owner:** Sidique Jeleel, management body
**Enforced by:** `scripts/ops/deploy.sh` → `scripts/ops/release_gate.py`
**Recorded in:** `release_records`
**Version:** 1.0 — 30 November 2026
**Next review:** 30 May 2027

This states how a change to GDS OS is assessed before it reaches production, what is recorded about it, and what the
record does and does not prove. It exists because the deploy path ran a test suite and an HTTP smoke test and nothing
else: no secret scan, no static analysis, no dependency check, and no record of the change itself.

## 1. Scope

Every deploy of the platform through `scripts/ops/deploy.sh`. That is the only path by which code reaches
`app.globaldigitalsecurity.io` and `api.globaldigitalsecurity.io`, so it is the only place a gate can be enforced
rather than requested.

Out of scope: changes made directly on the host outside a release (a hand-edited nginx block, a manual SQL statement).
Those are defects in themselves and are recorded as such when found; this control cannot prevent them, only detect
their absence from the record.

## 2. Classification

The risk of a change is classified by the areas it touches, not by how many lines it moves:

| Risk | Areas |
|---|---|
| **high** | `migrations/`, authentication and tenant-binding code, RLS, nginx or supervisor configuration, the deploy script itself, `docs/security/`, `.env` |
| **low** | tests, documentation, Markdown only |
| **medium** | everything else |

The classification is recorded with the change. It drives review attention, not the gate: the gate's blocking rules
are the same at every classification, because a secret does not care what area it was committed in.

## 3. The gate

Four things are measured before anything is installed or migrated, so a blocked release never touches the host:

1. **Secrets** — `gitleaks` over the commits in this release, not over the whole history. A secret introduced by this
   change blocks the release.
2. **Static analysis** — `semgrep` (the Python security ruleset) over the Python files this release changed, capped at
   twelve files and 300 KB each. A new error-severity finding blocks the release. Files skipped for size or count are
   recorded as skipped, never counted as clean.
3. **Dependencies** — `trivy` against `apps/api/requirements.txt`, counting advisories by severity and naming every
   critical with its package.
4. **The change itself** — files, insertions, deletions, the areas touched, and the risk classification.

**Blocking rules are ratchets against the previous release.** This tree already carries one critical dependency
advisory and ten high ones, so a gate that blocked on any finding would block every deploy and be switched off within
a week. It blocks on what a change introduces: a secret, a critical advisory not carried by the previous release, a
new static-analysis error, or a release where no scanner could run at all. The first recorded release establishes the
baseline instead of being blocked by debt that predates it.

## 4. Records

Every gate run writes one row to `release_records`, keyed on the commit sha: what changed, the risk classification,
each scanner's status and counts, the criticals carried, the criticals introduced, the scanner versions and the
duration.

`promoted` is set only after the smoke test passes, by `release_gate.py --promote`. **A gate verdict is not a
release.** The collector compares the newest promoted record against the sha the running API reports on
`/health/version`, so a release with no record, or a record for code that is not running, fails the control.

A scanner that could not run is recorded as `not_run` with its reason, and the collector fails a release whose
scanners all report `not_run`. Silence is never recorded as a pass.

## 5. Exceptions

There is no override flag. A blocked release is fixed, or the blocking finding is triaged in the findings register
with its measured reason and the dependency baseline is refreshed deliberately — which leaves a record of the
decision. An emergency deploy that bypassed the gate would have no record and would fail the control, which is the
intended outcome.

## 6. Limitations

- **The gate measures what the scanners can see.** It catches a committed credential, a Python anti-pattern and a
  known dependency advisory. It does not catch a logic flaw, an authorisation mistake or a design error. A release
  that passes is not a release that is correct.
- **Static analysis covers the changed files only**, and only up to twelve of them. A defect in an untouched file is
  not in scope of any given release.
- **Dependency scanning reads the manifest, not the running venv.** A package installed but absent from
  `requirements.txt` is invisible here; `check_requirements_drift.py` covers that gap separately.
- **Nothing enforces a reviewer.** The record proves a change was assessed by a gate; it does not prove a second
  person read it, and on a single-operator platform that is a real limit worth stating rather than implying.
