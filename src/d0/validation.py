# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Secret-safe validation diagnostics shared by user and release documents."""

from pydantic import ValidationError


def validation_details(error: ValidationError) -> str:
    """Format locations and messages without echoing rejected input values."""
    details = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"]) or "document"
        details.append(f"{location}: {item['msg']}")
    return "; ".join(details)
