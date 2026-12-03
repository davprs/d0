# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Shell-free browser/API subprocess orchestration with attributable logs."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from d0.acceptance.canonical import sha256_file
from d0.acceptance.redaction import Redactor
from d0.acceptance.results import Artifact


class SubprocessAssertionError(AssertionError):
    """A failed assertion whose redacted artifact must remain referenced."""

    def __init__(self, message: str, artifact: Artifact) -> None:
        super().__init__(message)
        self.artifact = artifact


class CheckOrchestrator(Protocol):
    """The narrow browser/API execution seam used by configuration runners."""

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        artifact: Path,
        artifact_name: str,
        environment: Mapping[str, str],
        timeout_seconds: float,
    ) -> Artifact: ...


class SubprocessOrchestrator:
    """Run one assertion exactly once; nonzero status is never retried."""

    def __init__(self, redactor: Redactor | None = None) -> None:
        self._redactor = redactor or Redactor.from_environment()

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        artifact: Path,
        artifact_name: str,
        environment: Mapping[str, str],
        timeout_seconds: float,
    ) -> Artifact:
        if not command:
            raise ValueError("subprocess command cannot be empty")
        child_environment = dict(os.environ)
        child_environment.update(environment)
        try:
            completed = subprocess.run(  # noqa: S603 - manifest argv is intentional, no shell
                list(command),
                cwd=cwd,
                env=child_environment,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
                shell=False,
            )
            output = _attributed_output(completed.stdout, completed.stderr)
            returncode = completed.returncode
        except subprocess.TimeoutExpired as error:
            output = (
                _attributed_output(_output_text(error.stdout), _output_text(error.stderr))
                + f"--- harness ---\nTimeoutExpired: {error}\n"
            )
            returncode = 124
        except OSError as error:
            output = f"harness: {type(error).__name__}: {error}\n"
            returncode = 126
        self._redactor.with_environment(environment).write_text(artifact, output)
        evidence = Artifact(path=artifact_name, sha256=sha256_file(artifact))
        if returncode != 0:
            raise SubprocessAssertionError(
                f"subprocess exited {returncode}; redacted evidence: {artifact_name}",
                evidence,
            )
        return evidence


def _output_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode(errors="replace") if isinstance(value, bytes) else value


def _attributed_output(stdout: str, stderr: str) -> str:
    return f"--- stdout ---\n{stdout}--- stderr ---\n{stderr}"
