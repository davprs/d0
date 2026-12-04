# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Configuration runner and the small generation adapter reserved for #31."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from d0.acceptance.canonical import sha256_file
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
        live: bool = False,
    ) -> None:
        self._matrix = matrix
        self._configuration = configuration
        self._source_revision = source_revision
        self._adapter = adapter
        self._output_root = output_root
        self._redactor = redactor or Redactor.from_environment()
        self._orchestrator = orchestrator or SubprocessOrchestrator(self._redactor)
        self._live = live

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
                if definition.live and not self._live:
                    evidence.append(
                        CheckEvidence.single(
                            ref,
                            False,
                            "NOT_RUN",
                            "live production services and browsers require LIVE=1; "
                            "offline execution attempted no live check",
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
                    retained = self._retained_live_artifacts(
                        definition, artifact_dir, validate=False
                    )
                    evidence.append(
                        CheckEvidence.single(
                            ref,
                            definition.required,
                            "FAIL",
                            self._redactor.text(str(error)),
                            artifacts=(error.artifact, *retained),
                        )
                    )
                except (AssertionError, InfrastructureError) as error:
                    if definition.kind == "generation":
                        generation_failed = True
                    retained = self._retained_live_artifacts(
                        definition, artifact_dir, validate=False
                    )
                    log = artifact_dir / f"{definition.ref.replace('/', '-')}.log"
                    if definition.live and definition.phase == "browser" and log.is_file():
                        retained = (
                            Artifact(
                                path=f"artifacts/{self._configuration.id}/{log.name}",
                                sha256=sha256_file(log),
                            ),
                            *retained,
                        )
                    evidence.append(
                        CheckEvidence.single(
                            ref,
                            definition.required,
                            "FAIL",
                            self._redactor.text(str(error) or type(error).__name__),
                            artifacts=retained,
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
                "D0_ARTIFACT_DIR": str(artifact_dir.resolve()),
                "D0_LIVE": "1" if self._live else "0",
                "D0_VARIANTS": json.dumps(
                    self._configuration.selection.variant_map, sort_keys=True
                ),
            }
            primary = self._orchestrator.run(
                definition.command,
                cwd=generated,
                artifact=artifact,
                artifact_name=artifact_name,
                environment=environment,
                timeout_seconds=definition.timeout_seconds,
            )
            retained = self._retained_live_artifacts(definition, artifact_dir, validate=True)
            return (primary, *retained)
        elif definition.kind == "fixture":
            # Fixture-only capability proof; this is never presented as real browser/API evidence.
            if source_tree_hash(generated) != generation.source_hash:
                raise AssertionError("fixture mutated generated source after hashing")
        else:
            raise AssertionError(f"unsupported acceptance check kind: {definition.kind}")
        return ()

    def _retained_live_artifacts(
        self, definition: CheckDefinition, artifact_dir: Path, *, validate: bool
    ) -> tuple[Artifact, ...]:
        if not definition.live or definition.phase != "browser":
            return ()
        names = (
            "browser-chromium.json",
            "browser-firefox.json",
            "browser-webkit.json",
            "frontend-build.json",
        )
        retained: list[Artifact] = []
        for name in names:
            result = artifact_dir / name
            if not result.is_file():
                if validate:
                    raise AssertionError(f"live browser evidence is missing {name}")
                continue
            if validate:
                try:
                    document = json.loads(result.read_text(encoding="utf-8"))
                except (OSError, ValueError) as error:
                    raise AssertionError(
                        f"invalid live browser evidence {name}: {error}"
                    ) from error
                if name.startswith("browser-"):
                    stats = document.get("stats") if isinstance(document, dict) else None
                    if not isinstance(stats, dict) or any(
                        not isinstance(stats.get(key), int)
                        for key in ("expected", "unexpected", "flaky", "skipped")
                    ):
                        raise AssertionError(f"Playwright stats are missing from {name}")
                    if (
                        stats["expected"] < 1
                        or stats["unexpected"] != 0
                        or stats["flaky"] != 0
                        or stats["skipped"] != 0
                    ):
                        raise AssertionError(f"Playwright did not record a clean PASS in {name}")
                else:
                    details = document if isinstance(document, dict) else {}
                    theme = details.get("theme")
                    if (
                        not isinstance(details.get("totalBytes"), int)
                        or details["totalBytes"] < 1
                        or not isinstance(theme, dict)
                        or not isinstance(theme.get("enabled"), bool)
                        or not isinstance(theme.get("light"), dict)
                        or not isinstance(theme.get("dark"), dict)
                    ):
                        raise AssertionError(
                            "frontend-build.json lacks size and theme identity evidence"
                        )
            retained.append(
                Artifact(
                    path=f"artifacts/{self._configuration.id}/{name}",
                    sha256=sha256_file(result),
                )
            )
        return tuple(retained)
