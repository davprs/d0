# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""RFC 9457 Problem Details with correlation and no internal leakage."""

from typing import Any
from uuid import uuid4

from flask import Response, current_app, g, jsonify


def problem(
    status: int,
    title: str,
    detail: str,
    code: str,
    *,
    errors: list[dict[str, Any]] | None = None,
) -> tuple[Response, int]:
    correlation_id = getattr(g, "correlation_id", None) or uuid4().hex
    body: dict[str, Any] = {
        "type": f"urn:d0:error:{code}",
        "title": title,
        "status": status,
        "detail": detail,
        "instance": f"urn:uuid:{correlation_id}",
        "code": code,
        "correlation_id": correlation_id,
    }
    if errors is not None:
        body["errors"] = errors
    response = jsonify(body)
    response.mimetype = "application/problem+json"
    response.status_code = status
    response.headers["Cache-Control"] = "no-store"
    return response, status


def log_unexpected(error: Exception) -> None:
    current_app.logger.error(
        "Unhandled API exception (%s), correlation_id=%s",
        type(error).__name__,
        getattr(g, "correlation_id", "unassigned"),
    )
