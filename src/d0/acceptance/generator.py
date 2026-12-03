# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""The real deterministic generator behind the acceptance GenerationAdapter seam."""

from pathlib import Path

from d0.acceptance.matrix import Selection
from d0.acceptance.runner import GenerationOutcome
from d0.acceptance.source import source_tree_hash
from d0.catalog import Release
from d0.errors import D0Error
from d0.generator import materialize, write_atomic
from d0.profile import parse_profile


class GeneratorAdapter:
    """Resolve only canonical features/variants and hash the generated tracked source."""

    def generate(self, selection: Selection, destination: Path) -> GenerationOutcome:
        modules = sorted({*selection.features, *selection.variant_map.values()})
        try:
            profile = parse_profile(
                {
                    "schema_version": 1,
                    "project": {"name": "acceptance-fixture"},
                    "modules": modules,
                },
                source=selection.id,
            )
            release = Release.bundled()
            resolved = release.normalize(profile)
            write_atomic(materialize(resolved, release), destination)
        except D0Error as error:
            raise AssertionError(str(error)) from error
        return GenerationOutcome(source_hash=source_tree_hash(destination))
