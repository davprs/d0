# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Strict user Project Profiles and canonical, fully resolved generation inputs."""

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from d0.errors import D0Error, ProfileError
from d0.validation import validation_details
from d0.yaml_io import dump_yaml, read_yaml

PROFILE_SCHEMA_VERSION = 1


class StrictModel(BaseModel):
    """A frozen model that rejects coercions and undeclared keys."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ProjectIdentity(StrictModel):
    """The only project values owned by a Project Profile."""

    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")


class ProjectProfile(StrictModel):
    """User-owned feature selection; versions and overlays are deliberately absent."""

    schema_version: Literal[1]
    project: ProjectIdentity
    modules: list[str] = Field(default_factory=list)

    @field_validator("modules")
    @classmethod
    def module_names_are_unique_and_valid(cls, modules: list[str]) -> list[str]:
        if len(modules) != len(set(modules)):
            raise ValueError("modules must not contain duplicates")
        for module in modules:
            if not module or any(
                character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in module
            ):
                raise ValueError(
                    "module names must contain only lowercase letters, digits, and '-'"
                )
        return modules


class CatalogIdentity(StrictModel):
    """The immutable release coordinates used during normalization."""

    release: str
    catalog_version: int
    lock_version: int


class ResolvedProfile(StrictModel):
    """Resolved generation input, distinct from the user's version-free Project Profile."""

    schema_version: Literal[1]
    pack_format: int
    catalog: CatalogIdentity
    project: ProjectIdentity
    modules: list[str]
    dependencies: dict[str, str]

    def to_yaml(self) -> str:
        """Return the stable public representation used by the CLI and tests."""
        return dump_yaml(self.model_dump(mode="python"))


def _validation_diagnostic(error: ValidationError, *, source: str) -> ProfileError:
    return ProfileError(f"Invalid Project Profile '{source}': {validation_details(error)}")


def parse_profile(data: Any, *, source: str = "<memory>") -> ProjectProfile:
    """Validate already parsed YAML while sanitizing all validation diagnostics."""
    try:
        return ProjectProfile.model_validate(data)
    except ValidationError as error:
        raise _validation_diagnostic(error, source=source) from error


def load_profile(path: Path) -> ProjectProfile:
    """Load a strict ``d0.yaml`` Project Profile."""
    try:
        data = read_yaml(path, label="Project Profile")
    except D0Error as error:
        raise ProfileError(str(error)) from error
    return parse_profile(data, source=str(path))
