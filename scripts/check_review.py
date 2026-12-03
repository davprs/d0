# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Require an independent maintainer approval on the pull request's current head."""

import argparse
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Any


def gh_json(*arguments: str) -> Any:
    """Call GitHub CLI with fixed arguments and decode its JSON response."""
    executable = shutil.which("gh")
    if executable is None:
        raise RuntimeError("GitHub CLI is required")
    result = subprocess.run(  # noqa: S603
        [executable, "api", *arguments], check=True, capture_output=True, text=True
    )
    return json.loads(result.stdout)


def find_independent_approval(
    author: str,
    current_head: str,
    reviews: list[Any],
    permission_for: Callable[[str], str | None],
) -> str | None:
    """Return an eligible maintainer, considering only each reviewer's latest review."""
    latest_by_reviewer: dict[str, Any] = {}
    for review in reviews:
        login = review.get("user", {}).get("login")
        if login:
            latest_by_reviewer[login] = review

    for login, review in latest_by_reviewer.items():
        if (
            login == author
            or review.get("state") != "APPROVED"
            or review.get("commit_id") != current_head
        ):
            continue
        if permission_for(login) in {"admin", "maintain"}:
            return login
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, help="owner/repository")
    parser.add_argument("--pull-request", required=True, type=int)
    parser.add_argument("--head-sha", required=True)
    args = parser.parse_args()

    pull = gh_json(f"repos/{args.repository}/pulls/{args.pull_request}")
    author = pull["user"]["login"]
    current_head = pull["head"]["sha"]
    if current_head != args.head_sha:
        print("REVIEW: event head does not match the pull request's current head", file=sys.stderr)
        return 1

    pages = gh_json(
        f"repos/{args.repository}/pulls/{args.pull_request}/reviews",
        "--paginate",
        "--slurp",
        "--method",
        "GET",
        "-f",
        "per_page=100",
    )
    reviews = [review for page in pages for review in page]

    def permission_for(login: str) -> str | None:
        permission = gh_json(f"repos/{args.repository}/collaborators/{login}/permission").get(
            "permission"
        )
        return permission if isinstance(permission, str) else None

    approver = find_independent_approval(author, current_head, reviews, permission_for)
    if approver:
        print(f"Independent maintainer approval verified from {approver} at {current_head}.")
        return 0

    print(
        "REVIEW: no current-head approval from an independent maintainer; "
        "self-approval and stale approvals do not count",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
