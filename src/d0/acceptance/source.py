# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Targeted golden, pruning, source-hash, and deterministic-tree assertions."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from d0.acceptance.matrix import PruningAssertion
from d0.paths import validate_relative_path

_IGNORED_DIRECTORIES = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


def safe_relative_path(value: str) -> PurePosixPath:
    try:
        validate_relative_path(value)
    except ValueError as error:
        raise AssertionError(f"unsafe relative path: {value}") from error
    return PurePosixPath(value)


def source_tree_hash(root: Path) -> str:
    """Hash relative names, executable bits, symlinks, and bytes in stable order."""
    if not root.is_dir():
        raise AssertionError(f"generated source directory does not exist: {root}")
    digest = hashlib.sha256()
    entries = sorted(root.rglob("*"), key=lambda path: path.relative_to(root).as_posix())
    for entry in entries:
        relative = entry.relative_to(root)
        if any(part in _IGNORED_DIRECTORIES for part in relative.parts):
            continue
        encoded_path = relative.as_posix().encode()
        if entry.is_symlink():
            digest.update(b"L\0" + encoded_path + b"\0" + str(entry.readlink()).encode() + b"\0")
        elif entry.is_file():
            mode = "x" if entry.stat().st_mode & 0o111 else "-"
            digest.update(b"F" + mode.encode() + b"\0" + encoded_path + b"\0")
            digest.update(hashlib.sha256(entry.read_bytes()).digest())
            digest.update(b"\0")
        elif not entry.is_dir():
            raise AssertionError(f"unsupported generated source entry: {relative}")
    return digest.hexdigest()


def assert_source_hash(root: Path, expected: str) -> None:
    actual = source_tree_hash(root)
    if actual != expected:
        raise AssertionError(f"source hash mismatch: expected {expected}, got {actual}")


def assert_same_source(first: Path, second: Path) -> None:
    first_hash = source_tree_hash(first)
    second_hash = source_tree_hash(second)
    if first_hash != second_hash:
        raise AssertionError(
            f"double generation differs: {first_hash} != {second_hash}; "
            "compare generated trees outside acceptance artifacts"
        )


def assert_golden(root: Path, relative: str, expected: str) -> None:
    path = root.joinpath(*safe_relative_path(relative).parts)
    try:
        resolved_root = root.resolve(strict=True)
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(resolved_root):
            raise AssertionError(f"golden target escapes generated source: {relative}")
        actual = resolved.read_text(encoding="utf-8")
    except AssertionError:
        raise
    except (OSError, UnicodeError) as error:
        raise AssertionError(f"cannot read golden target {relative}: {error}") from error
    if actual != expected:
        raise AssertionError(
            f"golden mismatch for {relative}: expected {expected!r}, got {actual!r}"
        )


def assert_pruning(root: Path, assertions: tuple[PruningAssertion, ...]) -> None:
    """Assert both retained and removed artifacts; absence is never a PASS by omission."""
    failures: list[str] = []
    for assertion in assertions:
        path = root.joinpath(*safe_relative_path(assertion.path).parts)
        present = path.exists() or path.is_symlink()
        if present != assertion.present:
            expectation = "retained" if assertion.present else "pruned"
            failures.append(f"{assertion.path} must be {expectation}")
    if failures:
        raise AssertionError("; ".join(failures))
