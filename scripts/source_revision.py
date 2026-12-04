# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Identify a clean commit or hash the exact uncommitted, unignored source tree."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

GIT = shutil.which("git")


def source_revision() -> str:
    if GIT is None:
        raise RuntimeError("git is required to identify the source tree")
    status = subprocess.run(  # noqa: S603 - fixed git argv in the source repository
        [GIT, "status", "--porcelain=v1", "--untracked-files=normal"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    if not status:
        return subprocess.run(  # noqa: S603 - fixed git argv in the source repository
            [GIT, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
        ).stdout.strip()
    paths = subprocess.run(  # noqa: S603 - fixed git argv in the source repository
        [GIT, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
    ).stdout.split(b"\0")
    digest = hashlib.sha256(b"d0.worktree-source/v1\0")
    for raw_path in sorted(path for path in paths if path):
        relative = raw_path.decode("utf-8", errors="surrogateescape")
        path = Path(relative)
        digest.update(raw_path + b"\0")
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            digest.update(b"deleted\0")
            continue
        digest.update(oct(mode & 0o777).encode("ascii") + b"\0")
        if path.is_symlink():
            digest.update(b"symlink\0" + os.readlink(path).encode() + b"\0")
        else:
            digest.update(b"file\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


if __name__ == "__main__":
    print(source_revision())
