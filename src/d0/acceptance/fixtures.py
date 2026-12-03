# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""A deterministic fixture adapter, explicitly not an application generator."""

from pathlib import Path

from d0.acceptance.matrix import Selection
from d0.acceptance.runner import GenerationOutcome
from d0.acceptance.source import source_tree_hash


class FixtureAdapter:
    """Create tiny source trees that prove matrix and pruning contracts."""

    def generate(self, selection: Selection, destination: Path) -> GenerationOutcome:
        if any(destination.iterdir()):
            raise AssertionError("fixture destination must be empty")
        (destination / "base.txt").write_text("d0 acceptance fixture\n", encoding="utf-8")
        (destination / "client.txt").write_text(
            f"client={selection.variant_map['client']}\n", encoding="utf-8"
        )
        if "fixture-api" in selection.features:
            (destination / "api.txt").write_text("fixture API\n", encoding="utf-8")
        if "fixture-browser" in selection.features:
            (destination / "browser.txt").write_text("fixture browser\n", encoding="utf-8")
        return GenerationOutcome(source_hash=source_tree_hash(destination))
