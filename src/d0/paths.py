# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Validation for every relative path that crosses a public generation boundary."""

from pathlib import PurePosixPath, PureWindowsPath


def validate_relative_path(value: str) -> str:
    """Return one canonical safe POSIX relative path or reject it."""
    path = PurePosixPath(value)
    if (
        not value
        or "\x00" in value
        or "\\" in value
        or bool(PureWindowsPath(value).drive)
        or path.is_absolute()
        or str(path) != value
        or value == "."
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ValueError("must be a normalized relative path without '..'")
    return value
