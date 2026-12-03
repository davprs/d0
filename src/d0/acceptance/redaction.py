# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Secret redaction applied before any acceptance text reaches disk."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

_REPLACEMENT = "<redacted>"
_CREDENTIAL_KEY = (
    r"(?:[a-z0-9]+[_-])*"
    r"(?:password|passwd|token|secret(?:[_-]?(?:key|access[_-]?key))?"
    r"|private[_-]?key|api[_-]?key|access[_-]?key)"
)
_SECRET_ASSIGNMENT = re.compile(
    rf"(?i)\b(?P<key>{_CREDENTIAL_KEY})(?P<separator>[\"']?\s*[:=]\s*)"
    rf"(?:(?P<quote>[\"'])(?P<quoted>.*?)(?P=quote)|(?P<bare>[^\s,;\"'}}]+))"
)
_BEARER = re.compile(r"(?i)\b(Bearer\s+)([^\s,;]+)")
_URL_CREDENTIALS = re.compile(r"\b([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")


class Redactor:
    """Redact explicit secrets and common credential forms deterministically."""

    def __init__(self, secrets: tuple[str, ...] = ()) -> None:
        self._secrets = tuple(sorted({value for value in secrets if value}, key=len, reverse=True))

    @classmethod
    def from_environment(cls, environ: dict[str, str] | None = None) -> Redactor:
        values = os.environ if environ is None else environ
        return cls().with_environment(values)

    def with_environment(self, environ: Mapping[str, str]) -> Redactor:
        """Include command-local credentials without discarding explicit secrets."""
        sensitive = (
            "TOKEN",
            "SECRET",
            "PASSWORD",
            "PASSWD",
            "API_KEY",
            "ACCESS_KEY",
            "SECRET_KEY",
            "PRIVATE_KEY",
        )
        values = tuple(value for key, value in environ.items() if key.upper().endswith(sensitive))
        return Redactor(self._secrets + values)

    def text(self, value: str) -> str:
        for secret in self._secrets:
            value = value.replace(secret, _REPLACEMENT)
        value = _BEARER.sub(lambda match: match.group(1) + _REPLACEMENT, value)
        value = _URL_CREDENTIALS.sub(
            lambda match: match.group(1) + _REPLACEMENT + "@" + match.group(0).split("@", 1)[1],
            value,
        )
        return _SECRET_ASSIGNMENT.sub(
            lambda match: (
                match.group("key")
                + match.group("separator")
                + (match.group("quote") or "")
                + _REPLACEMENT
                + (match.group("quote") or "")
            ),
            value,
        )

    def write_text(self, path: Path, value: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.text(value), encoding="utf-8")
