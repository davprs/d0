# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Acceptance evidence must identify the exact executed source tree."""

import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "scripts/source_revision.py"
GIT = shutil.which("git")
assert GIT is not None


def test_uncommitted_content_has_a_content_bound_identity(tmp_path: Path) -> None:
    def git(*arguments: str) -> str:
        return subprocess.run(  # noqa: S603 - fixed git executable and test-controlled arguments
            [GIT, *arguments],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def revision() -> str:
        return subprocess.run(  # noqa: S603 - repository-owned Python script
            [sys.executable, str(SCRIPT)],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "--quiet")
    git("config", "user.name", "Acceptance Test")
    git("config", "user.email", "acceptance@example.invalid")
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    source = tmp_path / "source.txt"
    source.write_text("committed\n", encoding="utf-8")
    git("add", ".gitignore", "source.txt")
    git("commit", "--quiet", "-m", "source")
    head = git("rev-parse", "HEAD")
    assert revision() == head

    source.write_text("modified\n", encoding="utf-8")
    (tmp_path / "untracked.txt").write_text("included\n", encoding="utf-8")
    (tmp_path / "ignored.txt").write_text("excluded\n", encoding="utf-8")
    first = revision()
    assert len(first) == 64
    assert first != head
    (tmp_path / "ignored.txt").write_text("still excluded\n", encoding="utf-8")
    assert revision() == first

    source.unlink()
    deleted = revision()
    assert len(deleted) == 64
    assert deleted not in {head, first}
    assert revision() == deleted

    source.write_text("modified again\n", encoding="utf-8")
    assert revision() not in {first, deleted}
