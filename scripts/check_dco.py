# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Require a Developer Certificate of Origin sign-off on every non-merge commit."""

import argparse
import re
import shutil
import subprocess
import sys

SIGNOFF = re.compile(r"(?m)^Signed-off-by:\s+.+<[^<>\s]+@[^<>\s]+>\s*$")


def git(*args: str) -> str:
    """Run a fixed-argument git query and return standard output."""
    executable = shutil.which("git")
    if executable is None:
        raise RuntimeError("git is required")
    return subprocess.run(  # noqa: S603
        [executable, *args], check=True, capture_output=True, text=True
    ).stdout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("range", help="commit range, for example origin/main..HEAD")
    args = parser.parse_args()
    commits = git("rev-list", "--no-merges", args.range).splitlines()
    missing = [
        commit for commit in commits if not SIGNOFF.search(git("show", "-s", "--format=%B", commit))
    ]
    if missing:
        for commit in missing:
            print(f"DCO: commit {commit} lacks a Signed-off-by trailer", file=sys.stderr)
        print(
            "Use git commit --signoff after confirming the DCO in CONTRIBUTING.md.", file=sys.stderr
        )
        return 1
    print(f"DCO sign-offs verified for {len(commits)} commit(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
