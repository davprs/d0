# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Validate repository-owned governance and accepted-decision records."""

import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORAGE_ADR = "docs/adr/0011-portable-s3-with-periodic-encrypted-backups.md"
REQUIRED_FILES = (
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "GLOSSARY.md",
    "LICENSE",
    "NOTICE",
    "SECURITY.md",
    STORAGE_ADR,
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


def check_required_files(root: Path) -> list[str]:
    return [
        f"missing required governance file: {relative}"
        for relative in REQUIRED_FILES
        if not (root / relative).is_file()
    ]


def check_adrs(root: Path) -> list[str]:
    errors: list[str] = []
    numbers = sorted(
        int(match.group(1))
        for path in (root / "docs/adr").glob("*.md")
        if (match := re.match(r"(\d{4})-", path.name))
    )
    if not numbers or numbers[0] != 1:
        errors.append("ADR numbering must start at 0001")
    duplicates = sorted(number for number, count in Counter(numbers).items() if count > 1)
    if duplicates:
        errors.append(f"duplicate ADR numbers: {duplicates}")
    if numbers and numbers != list(range(1, max(numbers) + 1)):
        errors.append("ADR numbering contains gaps")
    if numbers and max(numbers) < 17:
        errors.append("accepted ADRs 0001-0017 must be recorded")
    return errors


def check_glossary(root: Path) -> list[str]:
    path = root / "GLOSSARY.md"
    if not path.is_file():
        return []
    glossary = path.read_text(encoding="utf-8")
    return [
        f"glossary term missing: {term}"
        for term in REQUIRED_TERMS
        if f"**{term}**:" not in glossary
    ]


def check_storage_policy(root: Path) -> list[str]:
    path = root / STORAGE_ADR
    if not path.is_file():
        return []
    storage_adr = path.read_text(encoding="utf-8")
    if "non-stopping" not in storage_adr or "offline SILO volume snapshots" in storage_adr:
        return ["ADR 0011 must require non-stopping SILO backups"]
    return []


def check_security_policy(root: Path) -> list[str]:
    path = root / "SECURITY.md"
    if not path.is_file():
        return []
    security = path.read_text(encoding="utf-8")
    errors: list[str] = []
    if "https://github.com/davprs/d0/security/advisories/new" not in security:
        errors.append("SECURITY.md must link to private vulnerability reporting")
    if "latest stable minor" not in security:
        errors.append("SECURITY.md must define the latest-stable-minor support boundary")
    return errors


def check_package_license(root: Path) -> list[str]:
    path = root / "pyproject.toml"
    if path.is_file() and 'license = "Apache-2.0"' not in path.read_text(encoding="utf-8"):
        return ["pyproject.toml must declare Apache-2.0"]
    return []


def validate(root: Path = ROOT) -> list[str]:
    """Return actionable policy violations without reading any secret material."""
    errors = check_required_files(root)
    for check in (
        check_adrs,
        check_glossary,
        check_storage_policy,
        check_security_policy,
        check_package_license,
    ):
        errors.extend(check(root))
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
