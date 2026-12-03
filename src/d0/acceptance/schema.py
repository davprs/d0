# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Versioned JSON Schema validation with deterministic, actionable errors."""

from importlib.resources import files
from typing import cast

from jsonschema import Draft202012Validator

from d0.acceptance.canonical import ContractError, JsonObject


def _schema(name: str) -> JsonObject:
    resource = files("d0.acceptance").joinpath("schemas", name)
    import json

    value = json.loads(resource.read_text(encoding="utf-8"))
    return cast(JsonObject, value)


def validate_schema(document: object, schema_name: str) -> None:
    """Validate all schema errors rather than stopping at the first one."""
    validator = Draft202012Validator(_schema(schema_name))
    errors = sorted(validator.iter_errors(document), key=lambda error: list(error.absolute_path))
    if errors:
        details = []
        for error in errors:
            location = "/".join(str(part) for part in error.absolute_path) or "<root>"
            details.append(f"{location}: {error.message}")
        raise ContractError(f"{schema_name} validation failed: " + "; ".join(details))
