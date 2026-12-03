# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Deterministic structured mergers with attributable conflict diagnostics."""

import json
from dataclasses import dataclass
from typing import Any, Literal

from ruamel.yaml.error import YAMLError

from d0.errors import GenerationError
from d0.yaml_io import dump_yaml

MergeKind = Literal["yaml", "json", "text"]


@dataclass(frozen=True)
class MergeInput:
    """One pack-owned contribution to a structured output document."""

    pack: str
    target: str
    kind: MergeKind
    value: Any


def _record_origins(
    value: Any,
    path: tuple[str, ...],
    origin: str,
    origins: dict[tuple[str, ...], str],
) -> None:
    origins[path] = origin
    if isinstance(value, dict):
        for key, child in value.items():
            _record_origins(child, (*path, key), origin, origins)


def _merge_mapping(
    left: dict[str, Any],
    right: dict[str, Any],
    *,
    target: str,
    path: tuple[str, ...],
    right_origin: str,
    origins: dict[tuple[str, ...], str],
) -> dict[str, Any]:
    result = dict(left)
    for key in sorted(right):
        value = right[key]
        child_path = (*path, key)
        location = ".".join(child_path)
        if key not in result:
            result[key] = value
            _record_origins(value, child_path, right_origin, origins)
            continue
        previous = result[key]
        if isinstance(previous, dict) and isinstance(value, dict):
            result[key] = _merge_mapping(
                previous,
                value,
                target=target,
                path=child_path,
                right_origin=right_origin,
                origins=origins,
            )
        elif previous != value or type(previous) is not type(value):
            left_origin = origins.get(child_path, "unknown")
            raise GenerationError(
                f"Merge conflict in '{target}' at '{location}' between "
                f"packs '{left_origin}' and '{right_origin}'"
            )
    return result


def _has_string_mapping_keys(value: Any) -> bool:
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _has_string_mapping_keys(child) for key, child in value.items()
        )
    if isinstance(value, list):
        return all(_has_string_mapping_keys(child) for child in value)
    return True


def merge_documents(inputs: list[MergeInput]) -> dict[str, str]:
    """Merge contributions in pack order and return exact UTF-8 file contents."""
    grouped: dict[tuple[str, MergeKind], list[MergeInput]] = {}
    for item in inputs:
        grouped.setdefault((item.target, item.kind), []).append(item)

    targets = [target for target, _ in grouped]
    if len(targets) != len(set(targets)):
        raise GenerationError("The same output path uses multiple merger formats")

    rendered: dict[str, str] = {}
    for (target, kind), contributions in sorted(grouped.items()):
        ordered = sorted(contributions, key=lambda item: item.pack)
        if kind == "text":
            sections = []
            for item in ordered:
                if not isinstance(item.value, str):
                    raise GenerationError(
                        f"Text merger '{target}' from pack '{item.pack}' requires a string"
                    )
                sections.append(item.value.replace("\r\n", "\n").replace("\r", "\n").strip("\n"))
            rendered[target] = "\n\n".join(sections) + "\n"
            continue

        document: dict[str, Any] = {}
        origins: dict[tuple[str, ...], str] = {}
        for item in ordered:
            if not isinstance(item.value, dict) or not _has_string_mapping_keys(item.value):
                raise GenerationError(
                    f"Structured merger '{target}' from pack '{item.pack}' "
                    "requires a mapping with string keys"
                )
            document = _merge_mapping(
                document,
                item.value,
                target=target,
                path=(),
                right_origin=item.pack,
                origins=origins,
            )
        try:
            if kind == "json":
                rendered[target] = json.dumps(document, indent=2, sort_keys=True) + "\n"
            else:
                rendered[target] = dump_yaml(document)
        except (TypeError, ValueError, YAMLError) as error:
            raise GenerationError(
                f"Structured merger '{target}' contains a value unsupported by {kind.upper()}"
            ) from error
    return rendered
