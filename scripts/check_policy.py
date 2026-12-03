# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Validate repository-owned governance and accepted-decision records."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUIRED_FILES = (
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "GLOSSARY.md",
    "LICENSE",
    "NOTICE",
    "SECURITY.md",
    "docs/adr/0011-portable-s3-with-periodic-encrypted-backups.md",
    "docs/adr/0017-one-deployment-model-with-online-object-backups.md",
)
REQUIRED_TERMS = (
    "Project Profile",
    "Module Pack",
    "Supported Configuration",
    "Environment Overlay",
    "Handoff",
    "Stable Release",
    "Backup Contract",
    "Operational Telemetry",
    "Product Analytics",
    "Expected Matrix",
)


def validate() -> list[str]:
    """Return actionable policy violations without reading any secret material."""
    errors: list[str] = []
    for relative in REQUIRED_FILES:
        if not (ROOT / relative).is_file():
            errors.append(f"missing required governance file: {relative}")

    adr_dir = ROOT / "docs/adr"
    numbers = sorted(
        int(match.group(1))
        for path in adr_dir.glob("*.md")
        if (match := re.match(r"(\d{4})-", path.name))
    )
    if not numbers or numbers[0] != 1:
        errors.append("ADR numbering must start at 0001")
    duplicates = sorted({number for number in numbers if numbers.count(number) > 1})
    if duplicates:
        errors.append(f"duplicate ADR numbers: {duplicates}")
    if numbers and numbers != list(range(1, max(numbers) + 1)):
        errors.append("ADR numbering contains gaps")
    if numbers and max(numbers) < 17:
        errors.append("accepted ADRs 0001-0017 must be recorded")

    glossary = (ROOT / "GLOSSARY.md").read_text(encoding="utf-8")
    for term in REQUIRED_TERMS:
        if f"**{term}**:" not in glossary:
            errors.append(f"glossary term missing: {term}")

    storage_adr = (ROOT / REQUIRED_FILES[-2]).read_text(encoding="utf-8")
    if "non-stopping" not in storage_adr or "offline SILO volume snapshots" in storage_adr:
        errors.append("ADR 0011 must require non-stopping SILO backups")

    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    if "https://github.com/davprs/d0/security/advisories/new" not in security:
        errors.append("SECURITY.md must link to private vulnerability reporting")
    if "latest stable minor" not in security:
        errors.append("SECURITY.md must define the latest-stable-minor support boundary")

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if 'license = "Apache-2.0"' not in pyproject:
        errors.append("pyproject.toml must declare Apache-2.0")
    return errors


def main() -> int:
    errors = validate()
    for error in errors:
        print(f"POLICY: {error}", file=sys.stderr)
    if errors:
        return 1
    print("Policy and accepted-decision records are complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
