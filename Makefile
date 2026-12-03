# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

.DEFAULT_GOAL := check
BASE_REF ?= origin/main
REPO ?= davprs/d0
PR_NUMBER ?=
HEAD_SHA ?=
ACCEPTANCE_MANIFEST ?= acceptance/expected-matrix.json
ACCEPTANCE_OUTPUT ?= artifacts/acceptance
ACCEPTANCE_SOURCE_REVISION ?= $(shell git rev-parse HEAD)
ACCEPTANCE_SHARD_INDEX ?= 0
ACCEPTANCE_SHARD_COUNT ?= 1
GENERATOR_ACCEPTANCE_MANIFEST ?= acceptance/generator-matrix.json
GENERATOR_ACCEPTANCE_OUTPUT ?= artifacts/generator-acceptance

.PHONY: setup format format-check lint typecheck test package check-policy check-licenses check-dco check-review check acceptance-matrix acceptance-shard acceptance-run acceptance-aggregate acceptance-generator-run acceptance-generator-aggregate acceptance-check

setup:
	uv sync --frozen

format:
	uv run --frozen ruff format .

format-check:
	uv run --frozen ruff format --check .

lint:
	uv run --frozen ruff check .

typecheck:
	uv run --frozen mypy

test:
	uv run --frozen pytest

package:
	rm -rf dist
	uv run --frozen python -m build

check-policy:
	uv run --frozen python scripts/check_policy.py

check-licenses:
	uv run --frozen reuse lint

check-dco:
	uv run --frozen python scripts/check_dco.py "$(BASE_REF)..HEAD"

check-review:
	uv run --frozen python scripts/check_review.py --repository "$(REPO)" --pull-request "$(PR_NUMBER)" --head-sha "$(HEAD_SHA)"

acceptance-matrix:
	uv run --frozen d0-acceptance validate --manifest "$(ACCEPTANCE_MANIFEST)"

acceptance-shard: acceptance-matrix
	uv run --frozen d0-acceptance shard --manifest "$(ACCEPTANCE_MANIFEST)" --shard-index "$(ACCEPTANCE_SHARD_INDEX)" --shard-count "$(ACCEPTANCE_SHARD_COUNT)"

acceptance-run: acceptance-matrix
	uv run --frozen d0-acceptance run-fixture --manifest "$(ACCEPTANCE_MANIFEST)" --output-root "$(ACCEPTANCE_OUTPUT)" --source-revision "$(ACCEPTANCE_SOURCE_REVISION)" --shard-index "$(ACCEPTANCE_SHARD_INDEX)" --shard-count "$(ACCEPTANCE_SHARD_COUNT)"

acceptance-aggregate: acceptance-run
	uv run --frozen d0-acceptance aggregate --manifest "$(ACCEPTANCE_MANIFEST)" --results-dir "$(ACCEPTANCE_OUTPUT)/results" --artifacts-root "$(ACCEPTANCE_OUTPUT)" --source-revision "$(ACCEPTANCE_SOURCE_REVISION)" --output "$(ACCEPTANCE_OUTPUT)/summary.json"

acceptance-generator-run:
	uv run --frozen d0-acceptance validate --manifest "$(GENERATOR_ACCEPTANCE_MANIFEST)"
	uv run --frozen d0-acceptance run-generator --manifest "$(GENERATOR_ACCEPTANCE_MANIFEST)" --output-root "$(GENERATOR_ACCEPTANCE_OUTPUT)" --source-revision "$(ACCEPTANCE_SOURCE_REVISION)" --shard-index "$(ACCEPTANCE_SHARD_INDEX)" --shard-count "$(ACCEPTANCE_SHARD_COUNT)"

acceptance-generator-aggregate: acceptance-generator-run
	uv run --frozen d0-acceptance aggregate --manifest "$(GENERATOR_ACCEPTANCE_MANIFEST)" --results-dir "$(GENERATOR_ACCEPTANCE_OUTPUT)/results" --artifacts-root "$(GENERATOR_ACCEPTANCE_OUTPUT)" --source-revision "$(ACCEPTANCE_SOURCE_REVISION)" --output "$(GENERATOR_ACCEPTANCE_OUTPUT)/summary.json"

acceptance-check: acceptance-aggregate acceptance-generator-aggregate

check: check-policy check-licenses format-check lint typecheck test package
