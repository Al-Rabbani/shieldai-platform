"""Every figure in install/INSTALL.md that can be recomputed is recomputed here.

The guide is the document an installer follows. It said 120 migrations when there were 130, and described the
`m` range as ending at `m145` when it ends at `m155` - because the numbers were written once and the tree moved
under them. A count that disagrees with the tree is not a cosmetic defect: an installer who reads "120 files" and
sees 130 has to decide which document is lying, and the same document tells him the restore is mandatory.

The rules this test enforces:
  - a figure is either recomputed from the tree (and must match), or
  - it is a measurement of a database this repository cannot read (145 tables, 104 FORCE-RLS tables) and is left
    alone, because guessing it here would be worse than leaving it where it was measured.

The header names a source commit. It must be a real commit in this repository and an ancestor of HEAD, so it can
never become a fabricated SHA; it is not required to be HEAD, because the guide is not rewritten on every commit.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
GUIDE = REPO / "install" / "INSTALL.md"
MIGRATIONS = REPO / "migrations" / "security_isolation"
REQUIREMENTS = REPO / "apps" / "api" / "requirements.txt"
ENV_TEMPLATE = REPO / "install" / ".env.example"


def guide() -> str:
    return GUIDE.read_text(encoding="utf-8")


def migration_files() -> list[Path]:
    return sorted(MIGRATIONS.glob("*.sql"))


def version_of(path: Path) -> int:
    match = re.match(r"m?(\d+)", path.name)
    return int(match.group(1)) if match else 0


def tables_created(paths: list[Path]) -> set[str]:
    names: set[str] = set()
    pattern = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z_][\w.]*)", re.I)
    for path in paths:
        for match in pattern.finditer(path.read_text(errors="ignore")):
            names.add(match.group(1).split(".")[-1].lower())
    return names


def test_the_migration_count_matches_the_tree():
    count = len(migration_files())
    assert f"{count} files under `migrations/security_isolation/`" in guide(), (
        f"the guide does not state the measured migration count ({count})"
    )
    assert f"{count} files present" in guide(), "the verification table does not state the measured count"


def test_the_two_numbering_ranges_match_the_tree():
    files = migration_files()
    padded = [p for p in files if p.name[0].isdigit()]
    prefixed = [p for p in files if p.name.startswith("m")]
    text = guide()
    assert f"{len(padded)} files are zero-padded `001_` to `069_`" in text, len(padded)
    last = max(prefixed, key=version_of)
    first = min(prefixed, key=version_of)
    stated = re.search(r"(\d+) are\s*\n?\s*`(m\d+_)` to `(m\d+_)`", text.replace("   ", " "))
    assert stated, "the m-range sentence is gone or reshaped"
    assert int(stated.group(1)) == len(prefixed), f"guide says {stated.group(1)}, tree has {len(prefixed)}"
    # The guide writes the range with a trailing underscore (m094_), the file is m094_billing_event_definer.sql.
    assert stated.group(2).rstrip("_") == first.name[:4], f"guide says {stated.group(2)}, tree starts {first.name[:4]}"
    assert stated.group(3).rstrip("_") == last.name[:4], f"guide says {stated.group(3)}, tree ends {last.name[:4]}"


def test_the_stated_gaps_are_still_the_only_gaps():
    numbers = {version_of(p) for p in migration_files()}
    absent = [n for n in range(1, max(numbers) + 1) if n not in numbers]
    text = guide()
    assert "**070-093 are absent**" in text or "070-093 are absent" in text
    assert "**m128 is absent**" in text or "m128 is absent" in text
    runs = []
    for number in absent:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    rendered = [f"{r[0]:03d}-{r[-1]:03d}" if len(r) > 1 else f"m{r[0]:03d}" for r in runs]
    assert rendered == ["070-093", "m128"], f"the gaps are now {rendered}; the guide names two"


def test_the_requirements_pin_count_matches_the_manifest():
    pins = [line for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")]
    assert f"{len(pins)} pins" in guide(), f"guide does not state the measured {len(pins)} pins"


def test_the_required_env_count_matches_the_template():
    required = ENV_TEMPLATE.read_text(encoding="utf-8").count("[REQUIRED]")
    assert f"{required} `[REQUIRED]` entries" in guide(), f"guide does not state the measured {required}"


def test_the_table_split_is_recomputed_from_the_migrations():
    """76 created before m146 + 69 only in the dump = the 145 the restore produced. Applying the ten pending
    files adds 12 more, which the guide states so the two figures cannot contradict each other afterwards."""
    files = migration_files()
    applied = [p for p in files if version_of(p) < 146]
    pending = [p for p in files if version_of(p) >= 146]
    created_before = tables_created(applied)
    created_by_pending = tables_created(pending)
    total_dump_tables = 145  # measured from the 19 Dec restore: 145 public tables in db_gds_os
    text = guide()
    assert f"creates {len(created_before)} tables" in text, f"measured {len(created_before)}"
    assert f"The remaining {total_dump_tables - len(created_before)}" in text
    assert f"adds {len(created_by_pending)} tables" in text, f"measured {len(created_by_pending)}"
    assert len(created_before | created_by_pending) == len(created_before) + len(created_by_pending)


def test_the_guide_states_restore_before_migrate_and_the_refusal():
    text = guide()
    assert "**The order is restore, then migrate.**" in text
    assert "exit 5" in text, "the runner's refusal must be described, or an operator meets it unprepared"
    # The pending range's END moves every time a migration is added, so pin the number the tree actually
    # holds rather than a literal that turns red on a correct change (m156 landed with the trigger-queue fix).
    numbers = [int(re.match(r"m(\d+)", f.name).group(1)) for f in migration_files() if f.name.startswith("m")]
    highest = f"m{max(numbers)}"
    assert "m146" in text and highest in text, f"the guide does not name the pending range up to {highest}"


def test_the_named_source_commit_is_a_real_ancestor_of_head():
    """The guide must name a commit the tree can prove, not a fabricated SHA.

    SKIPPED IN THE SHIPPED ARCHIVE, and that is the point: `git archive` carries no .git, so the commit
    cannot be resolved there. This test failed the first time the bundle was extracted and run - the
    archive is a legitimate place to run the suite, so a guard that cannot hold there must say so rather
    than fail. Measured 23 Dec 2026: repo 2,392 passed; the same suite from the extracted archive 1 failed,
    this test, for exactly this reason.
    """
    if not (REPO / ".git").exists():
        pytest.skip("no git history in this tree (the shipped archive carries none), so the commit cannot be resolved")
    match = re.search(r"measured against source commit `([0-9a-f]{7,40})`", guide())
    assert match, "the guide names no source commit"
    sha = match.group(1)
    exists = subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=REPO,
                            capture_output=True, text=True)
    assert exists.returncode == 0, f"{sha} is not a commit in this repository"
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=REPO,
                              capture_output=True, text=True)
    assert ancestor.returncode == 0, f"{sha} is not an ancestor of HEAD"


def test_the_shipped_agent_script_parses():
    """It shipped with an IndentationError for weeks. A Python file in the tree that cannot be parsed is a defect
    even when it is off the install path, because the next reader has to stop and work out whether it matters."""
    import ast
    source = (REPO / ".agents" / "skills" / "sync_builder_to_agent.py").read_text(encoding="utf-8")
    ast.parse(source)
