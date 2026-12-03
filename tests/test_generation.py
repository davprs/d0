# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Public generated-file seam, clean-room determinism, pruning, and rollback."""

from pathlib import Path

import pytest
from conftest import tracked_tree, update_yaml, write_profile

from d0.catalog import Release
from d0.errors import GenerationError, ReleaseError
from d0.generator import generate_project, write_atomic
from d0.merge import MergeInput, merge_documents


def test_clean_room_double_generation_is_byte_identical(tmp_path: Path) -> None:
    first_room = tmp_path / "clean-one"
    second_room = tmp_path / "clean-two"
    first_room.mkdir()
    second_room.mkdir()
    modules = ["api", "angular-static", "postgres", "redis"]
    first_profile = write_profile(first_room / "d0.yaml", modules)
    second_profile = write_profile(second_room / "d0.yaml", list(reversed(modules)))

    first = generate_project(first_profile, first_room / "output")
    second = generate_project(second_profile, second_room / "output")

    assert tracked_tree(first.destination) == tracked_tree(second.destination)
    assert first.files == second.files
    assert first.profile.modules == ["angular-static", "api", "core", "postgres", "redis"]
    assert (first.destination / "d0.normalized.yaml").read_text(
        encoding="utf-8"
    ) == first.profile.to_yaml()
    assert not list(first.destination.rglob("*.pyc"))
    assert not list(first.destination.rglob("__pycache__"))

    for path in first.destination.rglob("*.py"):
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
    assert (first.destination / "frontend/package-lock.json").is_file()
    angular = (first.destination / "frontend/angular.json").read_text(encoding="utf-8")
    assert '"inlineCritical": false' in angular
    assert (first.destination / "db/versions/0001_notes.py").is_file()
    assert (first.destination / "compose.yaml").is_file()
    assert (first.destination / "chart/templates/resources.yaml").is_file()
    assert not (first.destination / "helm").exists()


def test_empty_profile_is_dependency_closed_and_prunes_retired_modules(tmp_path: Path) -> None:
    result = generate_project(write_profile(tmp_path / "d0.yaml", []), tmp_path / "minimal")
    root = result.destination

    assert result.profile.modules == ["angular-static", "api", "core", "postgres", "redis"]
    for retained in (
        "src/app/application.py",
        "frontend/package.json",
        "db/alembic.ini",
        "compose.yaml",
        "chart/Chart.yaml",
        "deploy/catalog.yaml",
        "deploy/overlays/production.example.yaml",
        "pyproject.toml",
    ):
        assert (root / retained).is_file()
    module_config = (root / "config/modules.yaml").read_text(encoding="utf-8")
    for absent in ("celery", "keycloak", "sqlite", "cache-memory", "cache-redis", "worker"):
        assert absent not in module_config


@pytest.mark.parametrize("modules", [[], ["api"], ["postgres"], ["angular-static"], ["redis"]])
def test_every_supported_partial_selection_normalizes_to_the_complete_application(
    tmp_path: Path, modules: list[str]
) -> None:
    result = generate_project(write_profile(tmp_path / "d0.yaml", modules), tmp_path / "minimal")
    root = result.destination
    assert result.profile.modules == ["angular-static", "api", "core", "postgres", "redis"]
    for retained in (
        "src/app/application.py",
        "frontend/package.json",
        "db/alembic.ini",
        "chart/templates/resources.yaml",
    ):
        assert (root / retained).is_file()
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "flask==3.1.3" in pyproject
    assert "sqlalchemy==2.1.9" in pyproject
    assert "redis==" in pyproject


@pytest.mark.parametrize(
    "target", ["compose.yaml", "chart/templates/handwritten.yaml", "helm/app.yaml"]
)
def test_pack_owned_target_topology_is_rejected_before_output(
    tmp_path: Path, bundled_release_copy: Path, target: str
) -> None:
    pack_path = bundled_release_copy / "packs/api/pack.yaml"

    def add_handwritten_topology(data: object) -> None:
        assert isinstance(data, dict)
        data["merges"].append({"target": target, "kind": "text", "value": "not engine-rendered\n"})

    update_yaml(pack_path, add_handwritten_topology)
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="must not hand-write deployment artifacts"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", []),
            destination,
            release=Release.from_path(bundled_release_copy),
        )
    assert not destination.exists()


def test_merger_conflict_fails_before_creating_destination(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    pack_path = bundled_release_copy / "packs/api/pack.yaml"

    def add_conflict(data: object) -> None:
        assert isinstance(data, dict)
        data["merges"].append(
            {
                "target": "config/modules.yaml",
                "kind": "yaml",
                "value": {"modules": {"core": {"owner": "api"}}},
            }
        )

    update_yaml(pack_path, add_conflict)
    release = Release.from_path(bundled_release_copy)
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="Merge conflict.*modules.core.owner.*api.*core"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", ["api", "postgres"]),
            destination,
            release=release,
        )
    assert not destination.exists()
    assert not list(tmp_path.glob(".output.d0-tmp-*"))


def test_merge_conflict_preserves_preexisting_empty_destination(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    pack_path = bundled_release_copy / "packs/api/pack.yaml"

    def add_conflict(data: object) -> None:
        assert isinstance(data, dict)
        data["merges"].append({"target": "NOTICE", "kind": "text", "value": {"not": "text"}})

    update_yaml(pack_path, add_conflict)
    destination = tmp_path / "output"
    destination.mkdir()
    with pytest.raises(GenerationError, match="Text merger.*requires a string"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", ["api", "postgres"]),
            destination,
            release=Release.from_path(bundled_release_copy),
        )
    assert destination.is_dir()
    assert list(destination.iterdir()) == []


def test_strict_template_failure_rolls_back_before_output(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    template = bundled_release_copy / "packs/core/templates/README.md.j2"
    template.write_text("{{ project.undeclared }}\n", encoding="utf-8")
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="README.md.j2.*UndefinedError"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", []),
            destination,
            release=Release.from_path(bundled_release_copy),
        )
    assert not destination.exists()
    assert not list(tmp_path.glob(".output.d0-tmp-*"))


def test_injected_write_failure_rolls_back_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_write_bytes = Path.write_bytes

    def fail_once(path: Path, data: bytes) -> int:
        if ".d0-tmp-" in str(path) and path.name == "README.md":
            raise OSError(5, "injected write failure")
        return original_write_bytes(path, data)

    monkeypatch.setattr(Path, "write_bytes", fail_once)
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="before destination.*committed"):
        generate_project(write_profile(tmp_path / "d0.yaml", []), destination)
    assert not destination.exists()
    assert not list(tmp_path.glob(".output.d0-tmp-*"))


def test_nonempty_destination_is_never_modified(tmp_path: Path) -> None:
    destination = tmp_path / "output"
    destination.mkdir()
    retained = destination / "keep.txt"
    retained.write_text("unchanged\n", encoding="utf-8")
    with pytest.raises(GenerationError, match="must be empty"):
        generate_project(write_profile(tmp_path / "d0.yaml", []), destination)
    assert retained.read_text(encoding="utf-8") == "unchanged\n"
    assert list(destination.iterdir()) == [retained]


def test_write_atomic_refuses_missing_parent(tmp_path: Path) -> None:
    with pytest.raises(GenerationError, match="parent.*must already exist"):
        write_atomic({"file.txt": "content\n"}, tmp_path / "missing/output")


@pytest.mark.parametrize(
    "relative",
    ["../outside", "/absolute", "a/./b", "a//b", "a/", "C:/outside", "C:outside", "bad\x00path"],
)
def test_write_atomic_rejects_unsafe_public_paths(tmp_path: Path, relative: str) -> None:
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="Invalid output path"):
        write_atomic({relative: "must not escape\n"}, destination)
    assert not destination.exists()
    assert not (tmp_path / "outside").exists()
    assert not (tmp_path / "a").exists()


def test_structured_mergers_reject_sequence_and_type_conflicts() -> None:
    with pytest.raises(GenerationError, match="items.*first.*second"):
        merge_documents(
            [
                MergeInput("first", "data.json", "json", {"items": [1, 2]}),
                MergeInput("second", "data.json", "json", {"items": [2, 1]}),
            ]
        )
    with pytest.raises(GenerationError, match="enabled"):
        merge_documents(
            [
                MergeInput("first", "data.yaml", "yaml", {"enabled": True}),
                MergeInput("second", "data.yaml", "yaml", {"enabled": 1}),
            ]
        )


def test_structured_mergers_reject_nested_non_string_keys() -> None:
    with pytest.raises(GenerationError, match="mapping with string keys"):
        merge_documents([MergeInput("fixture", "data.yaml", "yaml", {"nested": {1: "invalid"}})])


def test_missing_pack_template_fails_release_loading(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    (bundled_release_copy / "packs/api/templates/application.py.j2").unlink()
    with pytest.raises(ReleaseError, match="api.*template.*cannot be read"):
        Release.from_path(bundled_release_copy)
    assert not (tmp_path / "output").exists()
