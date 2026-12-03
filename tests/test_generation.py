# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Public generated-file seam, clean-room determinism, pruning, and rollback."""

import os
import subprocess
import sys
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
    modules = ["worker", "cache-redis", "postgres"]
    first_profile = write_profile(first_room / "d0.yaml", modules)
    second_profile = write_profile(second_room / "d0.yaml", ["postgres", "worker", "cache-redis"])

    first = generate_project(first_profile, first_room / "output")
    second = generate_project(second_profile, second_room / "output")

    assert tracked_tree(first.destination) == tracked_tree(second.destination)
    assert first.files == second.files
    assert len(first.files) == 19
    assert (first.destination / "d0.normalized.yaml").read_text(
        encoding="utf-8"
    ) == first.profile.to_yaml()
    assert not list(first.destination.rglob("*.pyc"))
    assert not list(first.destination.rglob("__pycache__"))

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(first.destination / "src")
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=first.destination,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "5 passed" in completed.stdout


def test_every_unselected_pack_contribution_is_pruned(tmp_path: Path) -> None:
    profile = write_profile(tmp_path / "d0.yaml", [])
    result = generate_project(profile, tmp_path / "core")
    root = result.destination

    assert result.files == (
        ".github/workflows/fixture.yml",
        "NOTICE",
        "README.md",
        "acceptance/modules.yaml",
        "config/modules.yaml",
        "d0.normalized.yaml",
        "docs/modules.md",
        "pyproject.toml",
        "src/fixture_project/__init__.py",
        "src/fixture_project/core.py",
        "tests/test_core.py",
    )
    combined = "\n".join(
        (root / name).read_text(encoding="utf-8")
        for name in (
            ".github/workflows/fixture.yml",
            "NOTICE",
            "acceptance/modules.yaml",
            "config/modules.yaml",
            "docs/modules.md",
            "pyproject.toml",
        )
    )
    for absent in ("web", "worker", "postgres", "sqlite", "cache-redis", "cache-memory"):
        assert absent not in combined
    assert "d0-fixture-core==1.0.0" in (root / "pyproject.toml").read_text(encoding="utf-8")
    assert not (root / "src/fixture_project/web.py").exists()
    assert not (root / "tests/test_web.py").exists()


def test_dependency_closure_retains_only_transitively_owned_contributions(tmp_path: Path) -> None:
    result = generate_project(
        write_profile(tmp_path / "d0.yaml", ["web", "postgres"]), tmp_path / "web"
    )
    root = result.destination
    assert result.profile.modules == ["core", "postgres", "web"]
    assert (root / "src/fixture_project/web.py").is_file()
    assert (root / "src/fixture_project/database.py").is_file()
    assert not (root / "src/fixture_project/worker.py").exists()
    assert not (root / "src/fixture_project/cache.py").exists()
    assert not (root / "tests/test_worker.py").exists()
    assert not (root / "tests/test_cache_redis.py").exists()
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "d0-fixture-web" in pyproject
    assert "d0-fixture-worker" not in pyproject
    assert "d0-fixture-cache" not in pyproject
    for path in (
        "NOTICE",
        "docs/modules.md",
        "config/modules.yaml",
        ".github/workflows/fixture.yml",
    ):
        content = (root / path).read_text(encoding="utf-8")
        assert "web" in content
        assert "worker" not in content
        assert "cache-redis" not in content


def test_merger_conflict_fails_before_creating_destination(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    pack_path = bundled_release_copy / "packs/web/pack.yaml"

    def add_conflict(data: object) -> None:
        assert isinstance(data, dict)
        data["merges"].append(
            {
                "target": "config/modules.yaml",
                "kind": "yaml",
                "value": {"modules": {"core": {"owner": "web"}}},
            }
        )

    update_yaml(pack_path, add_conflict)
    release = Release.from_path(bundled_release_copy)
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="Merge conflict.*modules.core.owner.*core.*web"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", ["web", "postgres"]),
            destination,
            release=release,
        )
    assert not destination.exists()
    assert not list(tmp_path.glob(".output.d0-tmp-*"))


def test_merge_conflict_preserves_preexisting_empty_destination(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    pack_path = bundled_release_copy / "packs/web/pack.yaml"

    def add_conflict(data: object) -> None:
        assert isinstance(data, dict)
        data["merges"].append({"target": "NOTICE", "kind": "text", "value": {"not": "text"}})

    update_yaml(pack_path, add_conflict)
    destination = tmp_path / "output"
    destination.mkdir()
    with pytest.raises(GenerationError, match="Text merger.*requires a string"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", ["web", "postgres"]),
            destination,
            release=Release.from_path(bundled_release_copy),
        )
    assert destination.is_dir()
    assert list(destination.iterdir()) == []


def test_strict_template_failure_rolls_back_before_output(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    template = bundled_release_copy / "packs/core/templates/core.py.j2"
    template.write_text("{{ project.undeclared }}\n", encoding="utf-8")
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="core.py.j2.*UndefinedError"):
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
        if ".d0-tmp-" in str(path) and path.name == "core.py":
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
    (bundled_release_copy / "packs/web/templates/web.py.j2").unlink()
    with pytest.raises(ReleaseError, match="web.*template.*cannot be read"):
        Release.from_path(bundled_release_copy)
    assert not (tmp_path / "output").exists()
