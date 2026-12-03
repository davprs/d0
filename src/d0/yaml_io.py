# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Small deterministic YAML boundary shared by profiles and release data."""

from collections.abc import Mapping, Sequence
from io import StringIO
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import MarkedYAMLError, YAMLError

from d0.errors import D0Error


def _parser() -> YAML:
    yaml = YAML(typ="safe")
    yaml.allow_duplicate_keys = False
    return yaml


def _location(error: MarkedYAMLError) -> str:
    mark = error.problem_mark or error.context_mark
    if mark is None:
        return ""
    return f" at line {mark.line + 1}, column {mark.column + 1}"


def read_yaml(path: Path, *, label: str) -> Any:
    """Read one YAML document without echoing potentially sensitive source text."""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeError as error:
        raise D0Error(f"Cannot read {label} '{path}': input is not valid UTF-8") from error
    except OSError as error:
        raise D0Error(f"Cannot read {label} '{path}': {error.strerror or 'I/O error'}") from error
    try:
        return _parser().load(text)
    except MarkedYAMLError as error:
        raise D0Error(f"Invalid YAML in {label} '{path}'{_location(error)}") from error
    except YAMLError as error:
        raise D0Error(f"Invalid YAML in {label} '{path}'") from error


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [_plain(item) for item in value]
    return value


def dump_yaml(value: Any) -> str:
    """Serialize data with stable key ordering, indentation, and a final newline."""
    stream = StringIO()
    yaml = YAML(typ="safe")
    yaml.default_flow_style = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 100
    yaml.dump(_plain(value), stream)
    result = stream.getvalue()
    return result if result.endswith("\n") else f"{result}\n"
