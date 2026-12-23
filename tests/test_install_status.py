"""install/STATUS.md is the page the installer reads first, so its claims are recomputed, not trusted.

The first version named a stale commit, claimed 120 migrations, and listed as blocker 1 that the repository had
"no container definitions anywhere in the repo for Temporal, Qdrant, MinIO, NATS and Neo4j" - while
scripts/ops/services_up.sh had defined all of them since the 28 November rebuild, and while a correction
appended to the same file said so. A handover page that tells the installer to invent what already exists costs
a day and teaches him to distrust the rest of the bundle.

These guards fail on a figure that disagrees with the tree, on a container definition claimed absent when it is
present, and on the artifact name disagreeing with the manifest.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STATUS = REPO / "install" / "STATUS.md"
MANIFEST = REPO / "docs" / "ops" / "handover-bundle-2026-12-23.md"
SERVICES_UP = REPO / "scripts" / "ops" / "services_up.sh"
MIGRATIONS = REPO / "migrations" / "security_isolation"


def page() -> str:
    return STATUS.read_text(encoding="utf-8")


def test_the_page_names_a_source_commit_that_is_an_ancestor_of_head():
    match = re.search(r"measured against source commit `([0-9a-f]{7,40})`", page())
    assert match, "the page names no source commit"
    sha = match.group(1)
    if not (REPO / ".git").exists():
        # git archive carries no .git. The archive run is covered by the manifest's recorded checksums instead.
        return
    resolved = subprocess.run(["git", "rev-parse", "--verify", f"{sha}^{{commit}}"], cwd=REPO,
                              capture_output=True, text=True)
    assert resolved.returncode == 0, f"{sha} is not a commit in this repository"
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=REPO)
    assert ancestor.returncode == 0, f"{sha} is not an ancestor of HEAD, so its figures describe another tree"


def test_the_migration_count_matches_the_tree():
    count = len(list(MIGRATIONS.glob("*.sql")))
    assert f"{count} files" in page() or f"{count} migrations" in page(), (
        f"the page does not state the measured migration count ({count})"
    )
    for number in ("131", "44", "86"):
        assert number in page(), f"the page no longer carries the measured figure {number}"


def test_the_page_does_not_claim_a_service_definition_is_absent_while_it_exists():
    text_ = page()
    defined = set(re.findall(r"docker run -d --name (\w+)", SERVICES_UP.read_text(encoding="utf-8")))
    assert {"nats", "neo4j", "qdrant", "seaweedfs", "temporal"} <= defined, (
        f"services_up.sh no longer defines every service the page names: {sorted(defined)}"
    )
    # The exact false sentence must not come back AS A CLAIM. The history section quotes it on purpose, to
    # record that it was wrong, so only the part above that section is a claim. (A guard that reads the whole
    # file matches the quotation - a trap this repository has hit before.)
    claims = text_.split("## History of this page")[0]
    for phrase in ("No container definitions anywhere in the repo",
                   "no container definitions anywhere in the repo"):
        assert phrase not in claims, "the page again claims the repo has no container definitions"


def test_the_page_states_the_pending_range_the_tree_holds():
    numbers = [int(re.match(r"m(\d+)", p.name).group(1)) for p in MIGRATIONS.glob("m*.sql")]
    assert f"m{max(numbers)}" in page(), f"the page does not name the highest migration, m{max(numbers)}"
    assert "m146" in page()


def test_the_page_points_at_the_release_record_instead_of_naming_an_archive():
    """A file inside an archive cannot name the archive it is in.

    The page named the artifact by hash once, which meant every re-cut required another re-cut to correct it -
    the regress the manifest exists to avoid. It now points at the release record, and this guard fails if a
    hardcoded archive name comes back.
    """
    text_ = page()
    assert "handover-bundle-2026-12-23.md" in text_, "the page no longer points at the release record"
    hardcoded = re.findall(r"gds-os-source-[0-9a-f]{7}\.tar\.gz\.gpg", text_)
    assert not hardcoded, (
        f"the page hardcodes {hardcoded}; the archive cannot name itself and a re-cut would make it stale"
    )
    assert MANIFEST.exists(), "the release record the page points at is not in the tree"


def test_the_page_keeps_its_begin_and_end_markers():
    """Sidique's requirement: one instruction that says where to begin and where to end."""
    text_ = page()
    assert "## Begin here" in text_
    assert "## Done means" in text_
    begin, end = text_.index("## Begin here"), text_.index("## Done means")
    assert begin < end, "the end marker must follow the begin marker"
    for required in ("/health/version", "migrate.py", "preflight.sh", "boot-unlock-decision.md"):
        assert required in text_, f"the sequence no longer mentions {required}"


def test_the_page_still_says_what_is_not_proven():
    """A status page that only lists what works is the failure this file exists to prevent."""
    text_ = page()
    for claim in ("has never been run end to end", "not a proven full-stack recovery",
                  "cannot build its own database"):
        assert claim in text_, f"the page dropped the limitation: {claim}"
