# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Release-owned catalog, locks, declarative packs, and dependency resolution."""

from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from d0.errors import D0Error, ProfileError, ReleaseError
from d0.merge import MergeKind
from d0.paths import validate_relative_path
from d0.profile import (
    CatalogIdentity,
    ProjectProfile,
    ResolvedProfile,
    StrictModel,
)
from d0.validation import validation_details
from d0.yaml_io import read_yaml

CATALOG_VERSION = 1
LOCK_VERSION = 1
PACK_FORMAT_VERSION = 1


class Artifact(StrictModel):
    """A strict Jinja template copied to one tracked-source path when selected."""

    source: str
    target: str
    when: str | list[str] | None = None
    unless: str | list[str] | None = None

    def active(self, modules: list[str]) -> bool:
        """Return whether this conditional contribution belongs to the selection."""
        required = [self.when] if isinstance(self.when, str) else self.when or []
        excluded = [self.unless] if isinstance(self.unless, str) else self.unless or []
        return all(module in modules for module in required) and not any(
            module in modules for module in excluded
        )

    @field_validator("source", "target")
    @classmethod
    def safe_path(cls, value: str) -> str:
        return validate_relative_path(value)


class MergeContribution(StrictModel):
    """Declarative data for a built-in structured merger, never a code hook."""

    target: str
    kind: MergeKind
    value: Any

    @field_validator("target")
    @classmethod
    def safe_path(cls, value: str) -> str:
        return validate_relative_path(value)


class ModulePack(StrictModel):
    """The complete non-executable instruction set for one Feature Module."""

    pack_format: int
    name: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    requires: list[str] = Field(default_factory=list)
    requires_variants: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    variant_group: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(default_factory=list)
    merges: list[MergeContribution] = Field(default_factory=list)


class VariantGroup(StrictModel):
    """A finite set with an optional release-owned default and one selection at most."""

    members: list[str]
    default: str | None = None


class CatalogData(StrictModel):
    catalog_version: int
    pack_format: int
    release: str
    base_pack: str
    packs: list[str]
    variant_groups: dict[str, VariantGroup] = Field(default_factory=dict)


class LockData(StrictModel):
    lock_version: int
    dependencies: dict[str, str]


@dataclass(frozen=True)
class Release:
    """An immutable in-memory release used by both CLI and agent-facing APIs."""

    catalog: CatalogData
    locks: dict[str, str]
    packs: dict[str, ModulePack]
    templates: dict[tuple[str, str], str]

    @classmethod
    def bundled(cls) -> "Release":
        """Load only package data shipped with this exact d0 distribution."""
        data = resources.files("d0").joinpath("data")
        with resources.as_file(data) as root:
            return cls.from_path(root)

    @classmethod
    def from_path(cls, root: Path) -> "Release":
        """Load a release fixture using the same validation as bundled data."""
        catalog = _validate(
            CatalogData,
            _read(root / "catalog.yaml", "catalog"),
            root / "catalog.yaml",
        )
        lock_data = _validate(
            LockData,
            _read(root / "locks.yaml", "dependency locks"),
            root / "locks.yaml",
        )
        if catalog.catalog_version != CATALOG_VERSION:
            raise ReleaseError(f"Unsupported catalog version {catalog.catalog_version}")
        if catalog.pack_format != PACK_FORMAT_VERSION:
            raise ReleaseError(f"Unsupported pack format {catalog.pack_format}")
        if lock_data.lock_version != LOCK_VERSION:
            raise ReleaseError(f"Unsupported lock version {lock_data.lock_version}")
        if len(catalog.packs) != len(set(catalog.packs)):
            raise ReleaseError("Catalog pack declarations must not contain duplicates")
        if catalog.base_pack not in catalog.packs:
            raise ReleaseError(f"Catalog base pack '{catalog.base_pack}' is not declared")

        pack_root = root / "packs"
        try:
            directories = {path.name for path in pack_root.iterdir() if path.is_dir()}
        except OSError as error:
            raise ReleaseError(f"Cannot inspect Module Pack directory '{pack_root}'") from error
        declared = set(catalog.packs)
        if directories != declared:
            missing = sorted(declared - directories)
            undeclared = sorted(directories - declared)
            details = []
            if missing:
                details.append(f"missing declarations: {', '.join(missing)}")
            if undeclared:
                details.append(f"undeclared directories: {', '.join(undeclared)}")
            raise ReleaseError("Catalog and pack directories disagree (" + "; ".join(details) + ")")

        packs: dict[str, ModulePack] = {}
        templates: dict[tuple[str, str], str] = {}
        for name in sorted(catalog.packs):
            pack_path = pack_root / name / "pack.yaml"
            pack = _validate(ModulePack, _read(pack_path, "Module Pack"), pack_path)
            if pack.name != name:
                raise ReleaseError(
                    f"Module Pack directory '{name}' declares different name '{pack.name}'"
                )
            if pack.pack_format != catalog.pack_format:
                raise ReleaseError(
                    f"Module Pack '{name}' uses pack format {pack.pack_format}; "
                    f"catalog requires {catalog.pack_format}"
                )
            packs[name] = pack
            for artifact in pack.artifacts:
                template_path = pack_root / name / artifact.source
                try:
                    templates[(name, artifact.source)] = template_path.read_text(encoding="utf-8")
                except (OSError, UnicodeError) as error:
                    raise ReleaseError(
                        f"Module Pack '{name}' template '{artifact.source}' cannot be read as UTF-8"
                    ) from error

        release = cls(catalog, dict(lock_data.dependencies), packs, templates)
        release._validate_relationships()
        return release

    def _validate_relationships(self) -> None:
        for name, pack in self.packs.items():
            for required in pack.requires:
                if required not in self.packs:
                    raise ReleaseError(
                        f"Module Pack '{name}' requires missing module declaration '{required}'"
                    )
                if required == name:
                    raise ReleaseError(f"Module Pack '{name}' cannot require itself")
            for conflict in pack.conflicts:
                if conflict not in self.packs:
                    raise ReleaseError(
                        f"Module Pack '{name}' conflicts with missing module "
                        f"declaration '{conflict}'"
                    )
            for required_group in pack.requires_variants:
                if required_group not in self.catalog.variant_groups:
                    raise ReleaseError(
                        f"Module Pack '{name}' requires missing variant group '{required_group}'"
                    )
            for dependency in pack.dependencies:
                if dependency not in self.locks:
                    raise ReleaseError(
                        f"Module Pack '{name}' dependency '{dependency}' has no release lock"
                    )

        grouped_members: dict[str, list[str]] = {}
        for name, pack in self.packs.items():
            if pack.variant_group is not None:
                if pack.variant_group not in self.catalog.variant_groups:
                    raise ReleaseError(
                        f"Module Pack '{name}' uses missing variant group '{pack.variant_group}'"
                    )
                grouped_members.setdefault(pack.variant_group, []).append(name)
        for group_name, group in self.catalog.variant_groups.items():
            if len(group.members) != len(set(group.members)) or not group.members:
                raise ReleaseError(
                    f"Variant group '{group_name}' must have unique, nonempty members"
                )
            if set(group.members) != set(grouped_members.get(group_name, [])):
                raise ReleaseError(
                    f"Variant group '{group_name}' members and Module Pack declarations disagree"
                )
            if any(member not in self.packs for member in group.members):
                raise ReleaseError(f"Variant group '{group_name}' references a missing Module Pack")
            if group.default is not None and group.default not in group.members:
                raise ReleaseError(f"Variant group '{group_name}' default is not a member")

    def normalize(self, profile: ProjectProfile) -> ResolvedProfile:
        """Resolve dependencies, variants, conflicts, and exact release locks."""
        selected = set(profile.modules)
        selected.add(self.catalog.base_pack)
        required_groups: set[str] = set()

        pending = sorted(selected)
        while pending:
            name = pending.pop(0)
            pack = self.packs.get(name)
            if pack is None:
                raise ProfileError(f"Unknown module '{name}' is not declared by this release")
            for required in pack.requires:
                if required not in selected:
                    selected.add(required)
                    pending.append(required)
            required_groups.update(pack.requires_variants)
            pending.sort()

        for group_name, group in sorted(self.catalog.variant_groups.items()):
            choices = sorted(selected.intersection(group.members))
            if len(choices) > 1:
                raise ProfileError(
                    f"Variant group '{group_name}' requires exactly one module; "
                    f"selected: {', '.join(choices)}"
                )
            if not choices and group_name in required_groups:
                if group.default is None:
                    raise ProfileError(
                        f"Variant group '{group_name}' requires exactly one of: "
                        f"{', '.join(sorted(group.members))}"
                    )
                selected.add(group.default)

        for name in sorted(selected):
            for conflict in self.packs[name].conflicts:
                if conflict in selected:
                    pair = ", ".join(sorted((name, conflict)))
                    raise ProfileError(f"Selected modules conflict: {pair}")

        modules = sorted(selected)
        dependencies = {
            dependency: self.locks[dependency]
            for dependency in sorted(
                {dependency for name in modules for dependency in self.packs[name].dependencies}
            )
        }
        return ResolvedProfile(
            schema_version=profile.schema_version,
            pack_format=self.catalog.pack_format,
            catalog=CatalogIdentity(
                release=self.catalog.release,
                catalog_version=self.catalog.catalog_version,
                lock_version=LOCK_VERSION,
            ),
            project=profile.project,
            modules=modules,
            dependencies=dependencies,
        )


def _read(path: Path, label: str) -> Any:
    try:
        return read_yaml(path, label=label)
    except D0Error as error:
        raise ReleaseError(str(error)) from error


def _validate[T: BaseModel](model: type[T], data: Any, path: Path) -> T:
    try:
        return model.model_validate(data)
    except ValidationError as error:
        raise ReleaseError(f"Invalid release data '{path}': {validation_details(error)}") from error
