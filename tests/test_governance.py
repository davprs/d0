# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Executable governance-policy fixtures."""

import shutil
from pathlib import Path

import pytest

from scripts.check_dco import has_signoff
from scripts.check_policy import REQUIRED_FILES, ROOT, STORAGE_ADR, validate
from scripts.check_review import find_independent_approval


def review(login: str, state: str, commit: str = "head") -> dict[str, object]:
    return {"user": {"login": login}, "state": state, "commit_id": commit}


def policy_repository(destination: Path) -> Path:
    for relative in (*REQUIRED_FILES, "pyproject.toml"):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)
    for source in (ROOT / "docs/adr").glob("*.md"):
        shutil.copy2(source, destination / "docs/adr" / source.name)
    return destination


def test_policy_records_are_complete() -> None:
    assert validate() == []


def test_policy_missing_file_is_an_actionable_error(tmp_path: Path) -> None:
    root = policy_repository(tmp_path)
    (root / "SECURITY.md").unlink()
    assert "missing required governance file: SECURITY.md" in validate(root)


def test_policy_rejects_duplicate_adr_numbers(tmp_path: Path) -> None:
    root = policy_repository(tmp_path)
    source = root / "docs/adr/0001-one-shot-profile-driven-generation.md"
    shutil.copy2(source, root / "docs/adr/0001-duplicate.md")
    assert "duplicate ADR numbers: [1]" in validate(root)


def test_policy_rejects_adr_gaps(tmp_path: Path) -> None:
    root = policy_repository(tmp_path)
    (root / "docs/adr/0002-accept-the-pruned-repository-before-handoff.md").unlink()
    assert "ADR numbering contains gaps" in validate(root)


def test_policy_rejects_missing_glossary_terms(tmp_path: Path) -> None:
    root = policy_repository(tmp_path)
    path = root / "GLOSSARY.md"
    path.write_text(path.read_text().replace("**Project Profile**:", "**Removed**:"))
    assert "glossary term missing: Project Profile" in validate(root)


def test_policy_rejects_cold_silo_backup_policy(tmp_path: Path) -> None:
    root = policy_repository(tmp_path)
    path = root / STORAGE_ADR
    path.write_text(path.read_text().replace("non-stopping", "offline"))
    assert "ADR 0011 must require non-stopping SILO backups" in validate(root)


def test_policy_requires_private_security_reporting(tmp_path: Path) -> None:
    root = policy_repository(tmp_path)
    path = root / "SECURITY.md"
    path.write_text(
        path.read_text().replace("https://github.com/davprs/d0/security/advisories/new", "")
    )
    assert "SECURITY.md must link to private vulnerability reporting" in validate(root)


@pytest.mark.parametrize(
    "message",
    [
        "Signed-off-by: Example Person <person@example.test>",
        "Subject\n\nSigned-off-by: Example Person <person@example.test>\n\nOrdinary body",
        "Subject\n\nSigned-off-by: Example Person",
        "Subject\nSigned-off-by: Example Person <person@example.test>",
    ],
)
def test_dco_rejects_missing_or_non_trailer_signoffs(message: str) -> None:
    assert not has_signoff(message)


def test_dco_requires_a_named_email_in_the_final_trailer_block() -> None:
    assert has_signoff("Subject\n\nSigned-off-by: Example Person <person@example.test>\n")
    assert has_signoff(
        "Subject\n\nReviewed-by: Other Person <other@example.test>\n"
        "Signed-off-by: Example Person <person@example.test>\n"
    )


def test_independent_current_head_maintainer_approval_passes() -> None:
    approver = find_independent_approval(
        "author", "head", [review("maintainer", "APPROVED")], {"maintainer": "admin"}.get
    )
    assert approver == "maintainer"


def test_self_approval_never_passes() -> None:
    assert (
        find_independent_approval(
            "author", "head", [review("author", "APPROVED")], lambda _: "admin"
        )
        is None
    )


def test_stale_approval_never_passes() -> None:
    assert (
        find_independent_approval(
            "author", "head", [review("maintainer", "APPROVED", "old")], lambda _: "admin"
        )
        is None
    )


def test_later_rejection_supersedes_approval() -> None:
    reviews = [review("maintainer", "APPROVED"), review("maintainer", "CHANGES_REQUESTED")]
    assert find_independent_approval("author", "head", reviews, lambda _: "admin") is None


def test_non_maintainer_approval_never_passes() -> None:
    assert (
        find_independent_approval(
            "author", "head", [review("contributor", "APPROVED")], lambda _: "read"
        )
        is None
    )
