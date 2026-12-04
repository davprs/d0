# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Configuration runner and the small generation adapter reserved for #31."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from d0.acceptance.lifecycle import InfrastructureError
from d0.acceptance.matrix import CheckDefinition, Configuration, ExpectedMatrix, Selection
from d0.acceptance.orchestration import (
    CheckOrchestrator,
    SubprocessAssertionError,
    SubprocessOrchestrator,
)
from d0.acceptance.redaction import Redactor
from d0.acceptance.results import (
    Artifact,
    CheckEvidence,
    ConfigurationResult,
    result_for,
    write_result,
)
from d0.acceptance.source import (
    assert_golden,
    assert_pruning,
    assert_same_source,
    assert_source_hash,
    source_tree_hash,
)


@dataclass(frozen=True)
class GenerationOutcome:
    """Generator output binding; source_hash must cover the generated source tree."""

    source_hash: str


class GenerationAdapter(Protocol):
    """Integration protocol for #31; no generator internals belong in the harness."""

    def generate(self, selection: Selection, destination: Path) -> GenerationOutcome:
        """Generate exactly one pruned source tree into an empty destination."""
        ...


@dataclass(frozen=True)
class RunOutcome:
    result: ConfigurationResult
    result_path: Path


class ConfigurationRunner:
    """Execute one matrix configuration and always emit versioned evidence."""

    def __init__(
        self,
        matrix: ExpectedMatrix,
        configuration: Configuration,
        source_revision: str,
        adapter: GenerationAdapter,
        output_root: Path,
        *,
        redactor: Redactor | None = None,
        orchestrator: CheckOrchestrator | None = None,
    ) -> None:
        self._matrix = matrix
        self._configuration = configuration
        self._source_revision = source_revision
        self._adapter = adapter
        self._output_root = output_root
        self._redactor = redactor or Redactor.from_environment()
        self._orchestrator = orchestrator or SubprocessOrchestrator(self._redactor)

    def run(self) -> RunOutcome:
        artifact_dir = self._output_root / "artifacts" / self._configuration.id
        artifact_dir.mkdir(parents=True, exist_ok=True)
        work_root = self._output_root / "work"
        work_root.mkdir(parents=True, exist_ok=True)
        evidence: list[CheckEvidence] = []
        with tempfile.TemporaryDirectory(prefix="generated-", dir=work_root) as temporary:
            generated = Path(temporary) / "first"
            generated.mkdir()
            generation: GenerationOutcome | None = None
            generation_failed = False
            ordered_refs = sorted(
                self._configuration.checks,
                key=lambda ref: self._matrix.checks[ref].kind != "generation",
            )
            for ref in ordered_refs:
                definition = self._matrix.checks[ref]
                if not definition.applicable(self._configuration.selection):
                    evidence.append(
                        CheckEvidence.single(
                            ref,
                            definition.required,
                            "INAPPLICABLE",
                            f"feature {definition.requires_feature} is pruned",
                        )
                    )
                    continue
                if generation_failed and definition.kind != "generation":
                    evidence.append(
                        CheckEvidence.single(
                            ref,
                            definition.required,
                            "NOT_RUN",
                            "generation failed; no assertion was attempted",
                        )
                    )
                    continue
                if definition.live and os.environ.get("D0_ACCEPTANCE_LIVE") != "1":
                    evidence.append(
                        CheckEvidence.single(
                            ref,
                            definition.required,
                            "NOT_RUN",
                            "live infrastructure was not requested; set LIVE=1",
                        )
                    )
                    continue
                try:
                    artifacts: tuple[Artifact, ...]
                    if definition.kind == "generation":
                        generation = self._adapter.generate(
                            self._configuration.selection, generated
                        )
                        artifacts = ()
                    else:
                        artifacts = self._execute(definition, generated, generation, artifact_dir)
                    evidence.append(
                        CheckEvidence.single(ref, definition.required, "PASS", artifacts=artifacts)
                    )
                except SubprocessAssertionError as error:
                    evidence.append(
                        CheckEvidence.single(
                            ref,
                            definition.required,
                            "FAIL",
                            self._redactor.text(str(error)),
                            artifacts=(error.artifact,),
                        )
                    )
                except (AssertionError, InfrastructureError) as error:
                    if definition.kind == "generation":
                        generation_failed = True
                    evidence.append(
                        CheckEvidence.single(
                            ref,
                            definition.required,
                            "FAIL",
                            self._redactor.text(str(error) or type(error).__name__),
                        )
                    )
        result = result_for(
            self._matrix, self._configuration, self._source_revision, tuple(evidence)
        )
        result_path = self._output_root / "results" / f"{self._configuration.id}.json"
        write_result(result_path, result)
        return RunOutcome(result=result, result_path=result_path)

    def _execute(
        self,
        definition: CheckDefinition,
        generated: Path,
        generation: GenerationOutcome | None,
        artifact_dir: Path,
    ) -> tuple[Artifact, ...]:
        if generation is None:
            raise AssertionError("generation evidence is unavailable")
        if definition.kind == "source_hash":
            assert_source_hash(generated, generation.source_hash)
        elif definition.kind == "double_generation":
            second = generated.parent / "second"
            second.mkdir()
            second_generation = self._adapter.generate(self._configuration.selection, second)
            if second_generation.source_hash != generation.source_hash:
                raise AssertionError("adapter returned different source hashes across generation")
            assert_same_source(generated, second)
            assert_source_hash(second, second_generation.source_hash)
        elif definition.kind == "pruning":
            assert_pruning(generated, definition.assertions)
        elif definition.kind == "golden":
            if definition.path is None or definition.expected is None:
                raise AssertionError("golden check requires path and expected content")
            assert_golden(generated, definition.path, definition.expected)
        elif definition.kind == "subprocess":
            artifact_name = (
                f"artifacts/{self._configuration.id}/{definition.ref.replace('/', '-')}.log"
            )
            artifact = artifact_dir / f"{definition.ref.replace('/', '-')}.log"
            environment = {
                "D0_CHECK_ID": definition.ref,
                "D0_CHECK_PHASE": definition.phase or "other",
                "D0_CONFIGURATION_ID": self._configuration.id,
                "D0_PROJECT_DIR": str(generated),
                "D0_SOURCE_REVISION": self._source_revision,
                "D0_VARIANTS": json.dumps(
                    self._configuration.selection.variant_map, sort_keys=True
                ),
            }
            return (
                self._orchestrator.run(
                    definition.command,
                    cwd=generated,
                    artifact=artifact,
                    artifact_name=artifact_name,
                    environment=environment,
                    timeout_seconds=definition.timeout_seconds,
                ),
            )
        elif definition.kind == "fixture":
            # Fixture-only capability proof; this is never presented as real browser/API evidence.
            if source_tree_hash(generated) != generation.source_hash:
                raise AssertionError("fixture mutated generated source after hashing")
        else:
            raise AssertionError(f"unsupported acceptance check kind: {definition.kind}")
        return ()
