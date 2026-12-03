# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Executable governance-policy fixtures."""

from scripts.check_dco import SIGNOFF
from scripts.check_policy import validate
from scripts.check_review import find_independent_approval


def review(login: str, state: str, commit: str = "head") -> dict[str, object]:
    return {"user": {"login": login}, "state": state, "commit_id": commit}


def test_policy_records_are_complete() -> None:
    assert validate() == []


def test_dco_requires_a_named_email_signoff() -> None:
    assert SIGNOFF.search("Subject\n\nSigned-off-by: Example Person <person@example.test>\n")
    assert not SIGNOFF.search("Subject\n\nSigned-off-by: Example Person\n")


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
