<!-- SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Acceptance harness

The acceptance harness proves release contracts before application modules are admitted. Its synthetic fixtures are harness tests only; the real minimal-application configuration runs through the production generator adapter and includes opt-in Compose and Kubernetes runtime evidence. GitHub Actions, GitLab CI, and local development all use the same provider-neutral JSON and commands.

## Public contracts

- [`acceptance/expected-matrix.json`](../acceptance/expected-matrix.json) is the canonical real minimal-application contract matrix, with three synthetic configurations separately retained in [`acceptance/fixture-matrix.json`](../acceptance/fixture-matrix.json) for harness contract tests. [`acceptance/generator-matrix.json`](../acceptance/generator-matrix.json) covers all 1,920 dependency-valid generator-core configurations through the real `GeneratorAdapter`: every frontend selection is crossed with `none`, `prometheus`, or `prometheus+grafana`, independently with or without `matomo`. Their `expected_configuration_count`, per-configuration `expected_check_count`, complete feature/variant selections, and declarative `pack/check` references make additions and removals reviewable and prevent silent count shrinkage.
- `d0.acceptance/schemas/expected-matrix-v1.schema.json` defines the exact manifest shape. Files must also be byte-for-byte canonical JSON: UTF-8, sorted object keys, two-space indentation, and a final newline. `d0.acceptance.canonical.write_json` is the canonical writer.
- `d0.acceptance/schemas/result-v1.schema.json` defines exact per-configuration results. Unknown fields, duplicate JSON keys, invalid statuses, and ambiguous evidence are rejected.
- `d0.acceptance/schemas/summary-v1.schema.json` defines the exact successful aggregate. Failed aggregation writes no successful summary.

A configuration ID is `cfg-` plus the full SHA-256 of the domain-separated compact canonical JSON containing **all** sorted features and sorted variant key/value selections. Reordering selections cannot change the ID; changing any selection must change it. There is no human-maintained ID to drift from the selection. Check applicability recognizes both features and selected variant values; a `requires_feature` name absent from the entire matrix is rejected rather than silently pruning a check.

Each result binds its configuration ID, Expected Matrix digest, and full source revision. Every expected check has exactly one result with an explicit status:

- `PASS`: the applicable assertion ran once and passed, or passed after recorded infrastructure-only failures.
- `FAIL`: the assertion or its infrastructure failed; aggregation always rejects it.
- `NOT_RUN`: execution did not happen; aggregation rejects it for every required check. A check marked `"live": true` is explicitly optional and `NOT_RUN` offline, but `LIVE=1` makes an actual `PASS` mandatory for every applicable live check, even when its manifest sets `"required": false` for offline execution.
- `INAPPLICABLE`: the named feature is pruned. A non-empty reason and an attempt with the same outcome are mandatory. A pruned check cannot be reported as `PASS`, and an applicable check cannot be reported as `INAPPLICABLE`.

The `quarantined` flag is always false in accepted evidence. Attempt numbers are consecutive, the final attempt matches the check status, and every earlier attempt must be `INFRASTRUCTURE_FAILURE`. Thus infrastructure recovery is attributable while assertion retries and retries into success are forbidden.

## Local commands

Install dependencies with `uv sync --frozen`. From the repository root:

```sh
make acceptance-matrix       # validate canonical manifest and exact count/references
make acceptance-shard ACCEPTANCE_SHARD_INDEX=0 ACCEPTANCE_SHARD_COUNT=2
make acceptance-run          # execute the canonical matrix through the real generator adapter
make acceptance-aggregate    # require the complete matrix, not just the latest shard
make acceptance-generator-run      # execute all 1,920 real generator-core configurations
make acceptance-generator-aggregate # require all 1,920 results and 29,604 checks
make acceptance-check              # offline matrices; live checks are optional NOT_RUN
make acceptance-check LIVE=1        # also require real production/browser PASS evidence
```

`ACCEPTANCE_OUTPUT` defaults to the ignored `artifacts/acceptance/` directory and `GENERATOR_ACCEPTANCE_OUTPUT` defaults to `artifacts/generator-acceptance/`. `ACCEPTANCE_SOURCE_REVISION` is HEAD for a clean worktree; otherwise `scripts/source_revision.py` records a SHA-256 over every tracked and unignored source path, mode, and content without staging files. The underlying CLI is available as `d0-acceptance validate`, `shard`, `run-fixture`, `run-generator`, and `aggregate`; use `--help` on each command. GitHub Actions runs the canonical matrix separately and divides the generator matrix into 16 deterministic shards of 120 configurations. Each shard uploads its complete output tree; a downstream job merges all 16 trees and performs one fail-closed aggregation for each matrix. A shard can never report release success independently.

Both real matrices register `core/live-compose` and `core/live-kubernetes`: once in the canonical minimal configuration and in the twelve runtime-representative generator-matrix configurations (ADR 0018): one per renderer and observability selection. Those twelve also register `angular/production-browser`. All 1,920 generator configurations still require offline generation, determinism, pruning, and generated-tests evidence. They are optional checks with explicit `NOT_RUN` evidence by default; `make acceptance-check LIVE=1` makes every applicable live check required, executes it with a bounded one-hour timeout, and captures redacted logs. Compose uses a unique project and isolated databases/restic repository; Kubernetes uses a unique owned namespace. Both include Chromium, and cleanup is limited to those owned resources. `D0_COMPOSE_MINIKUBE_STAGE=1` stages generated secret/TLS files and the Matomo operations drill's temporary wrapper/control/rights/restore-scratch paths into the matching Minikube VM paths when a remote Docker daemon is used; set `D0_COMPOSE_PUBLIC_HOST` to the daemon address for host-side HTTP checks. An offline aggregate is not live certification: final live evidence requires actual `PASS` status for every applicable live check in both matrices, not an aggregate containing optional `NOT_RUN` results.

Sharding sorts by canonical configuration ID and assigns `position % shard_count`. It is deterministic, exhaustive, disjoint, and never samples. A shard index is zero-based. Aggregation still requires the entire Expected Matrix, so a single shard can never masquerade as a release pass.

Aggregation rejects all of the following:

- missing, duplicate, extra, stale-digest, or wrong-source-revision configurations;
- missing, duplicate, extra, or required-flag-mismatched checks;
- `FAIL`, required `NOT_RUN`, quarantined, malformed, or assertion-retried evidence;
- pruned checks not explicitly marked `INAPPLICABLE` with a reason;
- missing, duplicate, unsafe, or hash-mismatched artifact references;
- non-sequential, status-mismatched, or more-than-three attempts;
- executed subprocess checks without a captured log.

## Generator adapter

The harness owns orchestration and evidence; the generator owns only generation. `GeneratorAdapter` implements this narrow protocol using the public release resolution, materialization, transactional write, and source-hash boundaries:

```python
from d0.acceptance.matrix import Selection
from d0.acceptance.runner import GenerationOutcome


class Adapter:
    def generate(self, selection: Selection, destination: Path) -> GenerationOutcome:
        # Generate the complete pruned tree into the empty destination.
        # Return d0.acceptance.source.source_tree_hash(destination).
        ...
```

`ConfigurationRunner` accepts the adapter, manifest configuration, source revision, and output root. It checks the returned source hash, generates a second isolated tree, compares both hashes and trees, runs positive/negative pruning and targeted golden checks, and then invokes applicable subprocess checks. Every pruning check must contain at least one retained and one pruned assertion. Generation failure marks dependent required checks `NOT_RUN`; it is never retried as an assertion. `FixtureAdapter` and `acceptance/fixture-matrix.json` exist only to exercise these contracts without application modules, including through `d0-acceptance run-fixture`; they are never canonical application evidence.

Browser and API checks use `CheckOrchestrator`. `SubprocessOrchestrator` executes an argument vector with `shell=False`, a bounded timeout, explicit `D0_*` context variables, and captured stdout/stderr. A command runs exactly once. Nonzero exit and timeout produce `FAIL` evidence with a hash-bound, redacted log; neither is retried. Timeout evidence retains partial stdout/stderr as well as the harness timeout diagnostic.

Every generator-matrix configuration additionally runs the production image build, real Compose services, smoke/static-integrity checks, CA-verified HTTPS allowed/denied exposure checks, and Chromium, Firefox, and WebKit. Each internally owned invocation derives a typed per-run overlay with a unique Compose namespace, resource names, image repositories, and image tags; the HTTPS exposure rerender reuses that same overlay identity. Preflight rejects exact-name and project-label collisions before startup. Cleanup verifies Compose and `d0.dev/run` ownership labels, removes named volumes only for internally owned runs, preserves volumes for externally supplied `COMPOSE_PROJECT_NAME` runs, and fails closed if cleanup or absence verification fails. Ordinary generated-project `make down` continues to preserve named volumes. The dedicated `angular/production-browser` evidence must include nonempty, clean-pass Playwright JSON for every engine and `frontend-build.json`; success without those files is invalid. Core Compose/Kubernetes browser-phase checks are not subject to that frontend report contract. Per-engine output directories retain failure screenshots and traces, and CI uploads both acceptance artifact trees. Browser source and evidence cross the Docker API with `docker cp` rather than host bind mounts, so rootless and rootful remote daemons use the same ownership-preserving path; the uniquely named browser container and its anonymous volumes are removed on both success and failure. Offline runs never execute these commands and record optional `NOT_RUN` instead of implying browser or service coverage.

Production images also run `frontend/scripts/inspect-build.mjs` and enforce `artifact-baseline.json`. The reviewed baseline has separate keys for all ten UI/Tailwind/themed-or-unthemed identities and was measured from real five-locale production builds. Inspection recursively includes nested localized artifacts, total and non-HTML byte/gzip totals, per-locale totals, and separate aggregate and per-locale light/dark rule-set sizes and hashes. Global totals are compared with the sum of baselines for exactly the selected locales, so subset builds cannot hide behind five-locale aggregates. The build rejects any increase greater than 10% in selected-locale global, per-locale, aggregate light/dark, or per-locale light/dark measurements, as well as missing measurements or a themed/unthemed identity mismatch.

## Compose and Kubernetes ownership

`ComposeLifecycle` generates a unique `d0-a-...` project per run/configuration, rejects any pre-existing container/network/volume, exact rendered resource-name collision (including unlabeled and custom `name:` resources), or declared external resource, and injects `d0.dev/acceptance-*` labels into every service, network, and declared volume through a harness-owned Compose override. It verifies all discovered resources before logs or `down --volumes`; one foreign or unlabeled resource prevents collection and cleanup. Anonymous volumes, which Docker need not label with a Compose project, are accepted only through mounts from verified owned containers. `DockerCli` is the real backend, while the small `ComposeBackend` protocol supports deterministic tests.

`KubernetesLifecycle` similarly creates a unique, bounded DNS-safe namespace with ownership labels. It never adopts an existing namespace and verifies labels immediately before deletion. `KubernetesCli` uses `kubectl create` rather than applying over an existing namespace and collects Pod/Event/log evidence without fetching Secret contents.

Both helpers have unique parallel-safe names, bounded infrastructure retries (at most three total attempts), and no assertion retry behavior. Partial startup is cleaned when ownership is proven. Failure logs are redacted and retained before cleanup; cleanup never deletes the evidence directory. Ownership uncertainty fails closed instead of risking user resources.

## Evidence and secrets

Artifact paths are canonical relative POSIX paths beneath the acceptance output root. Absolute paths, traversal, Windows drives, NUL, duplicates, missing files, symlink escapes, and digest mismatches are invalid. Golden reads likewise reject symlink escapes before reading content. `Redactor` removes explicit environment secrets, bearer tokens, URL credentials, and common bare/prefixed password/token/key assignments, including complete quoted values, before logs or failure messages are written. Do not put credentials in configuration IDs, manifest values, or source revisions. Acceptance artifacts remain ignored and are not generation state.

When real Module Packs change, their expected checks and every dependency-valid feature/finite-variant configuration must be added to the canonical and generator matrices in the same review. Fixture success is a harness contract test, never a substitute for real Compose, Helm, production-audit, module, or browser evidence.
