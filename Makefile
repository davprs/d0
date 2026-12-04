# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

.DEFAULT_GOAL := check
BASE_REF ?= origin/main
REPO ?= davprs/d0
PR_NUMBER ?=
HEAD_SHA ?=
ACCEPTANCE_MANIFEST ?= acceptance/expected-matrix.json
ACCEPTANCE_OUTPUT ?= artifacts/acceptance
ACCEPTANCE_SOURCE_REVISION ?= $(shell uv run --frozen python scripts/source_revision.py)
ACCEPTANCE_SHARD_INDEX ?= 0
ACCEPTANCE_SHARD_COUNT ?= 1
GENERATOR_ACCEPTANCE_MANIFEST ?= acceptance/generator-matrix.json
GENERATOR_ACCEPTANCE_OUTPUT ?= artifacts/generator-acceptance
DEPLOYMENT_CATALOG ?= deploy/catalog.yaml
DEPLOYMENT_OVERLAY ?= deploy/local.yaml
PRODUCTION_OVERLAY ?= deploy/production.yaml
DEPLOYMENT_OUTPUT ?= build/deployment
DEPLOYMENT_SERVICE ?= edge
DEPLOYMENT_TARGET ?= compose
PRODUCTION_REPORT ?= artifacts/acceptance/production.txt
LIVE ?= 0
export D0_ACCEPTANCE_LIVE = $(LIVE)
DEPLOYMENT_CLI = uv run --frozen python -m d0.deployment

.PHONY: setup format format-check lint typecheck test package check-policy check-licenses check-dco check-review check
.PHONY: acceptance-matrix acceptance-shard acceptance-run acceptance-aggregate acceptance-generator-run acceptance-generator-aggregate acceptance-check
.PHONY: deploy-setup check-prod compose-up compose-down helm-up helm-down deploy-rollout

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
	uv run --frozen d0-acceptance run-generator --manifest "$(ACCEPTANCE_MANIFEST)" --output-root "$(ACCEPTANCE_OUTPUT)" --source-revision "$(ACCEPTANCE_SOURCE_REVISION)" --shard-index "$(ACCEPTANCE_SHARD_INDEX)" --shard-count "$(ACCEPTANCE_SHARD_COUNT)" $(if $(filter 1,$(LIVE)),--live,)

acceptance-aggregate: acceptance-run
	uv run --frozen d0-acceptance aggregate --manifest "$(ACCEPTANCE_MANIFEST)" --results-dir "$(ACCEPTANCE_OUTPUT)/results" --artifacts-root "$(ACCEPTANCE_OUTPUT)" --source-revision "$(ACCEPTANCE_SOURCE_REVISION)" --output "$(ACCEPTANCE_OUTPUT)/summary.json" $(if $(filter 1,$(LIVE)),--live,)

acceptance-generator-run:
	uv run --frozen d0-acceptance validate --manifest "$(GENERATOR_ACCEPTANCE_MANIFEST)"
	uv run --frozen d0-acceptance run-generator --manifest "$(GENERATOR_ACCEPTANCE_MANIFEST)" --output-root "$(GENERATOR_ACCEPTANCE_OUTPUT)" --source-revision "$(ACCEPTANCE_SOURCE_REVISION)" --shard-index "$(ACCEPTANCE_SHARD_INDEX)" --shard-count "$(ACCEPTANCE_SHARD_COUNT)" $(if $(filter 1,$(LIVE)),--live,)

acceptance-generator-aggregate: acceptance-generator-run
	uv run --frozen d0-acceptance aggregate --manifest "$(GENERATOR_ACCEPTANCE_MANIFEST)" --results-dir "$(GENERATOR_ACCEPTANCE_OUTPUT)/results" --artifacts-root "$(GENERATOR_ACCEPTANCE_OUTPUT)" --source-revision "$(ACCEPTANCE_SOURCE_REVISION)" --output "$(GENERATOR_ACCEPTANCE_OUTPUT)/summary.json" $(if $(filter 1,$(LIVE)),--live,)

acceptance-check: acceptance-aggregate acceptance-generator-aggregate

deploy-setup:
	$(DEPLOYMENT_CLI) setup --catalog "$(DEPLOYMENT_CATALOG)" --overlay "$(DEPLOYMENT_OVERLAY)" --output "$(DEPLOYMENT_OUTPUT)"

check-prod:
	$(DEPLOYMENT_CLI) check-prod --catalog "$(DEPLOYMENT_CATALOG)" --overlay "$(PRODUCTION_OVERLAY)" --output "$(DEPLOYMENT_OUTPUT)" --report "$(PRODUCTION_REPORT)" $(if $(filter 1,$(LIVE)),--live,)

compose-up:
	$(DEPLOYMENT_CLI) compose-up --catalog "$(DEPLOYMENT_CATALOG)" --overlay "$(DEPLOYMENT_OVERLAY)" --output "$(DEPLOYMENT_OUTPUT)"

compose-down:
	$(DEPLOYMENT_CLI) compose-down --catalog "$(DEPLOYMENT_CATALOG)" --overlay "$(DEPLOYMENT_OVERLAY)" --output "$(DEPLOYMENT_OUTPUT)"

helm-up:
	$(DEPLOYMENT_CLI) helm-up --catalog "$(DEPLOYMENT_CATALOG)" --overlay "$(DEPLOYMENT_OVERLAY)" --output "$(DEPLOYMENT_OUTPUT)"

helm-down:
	$(DEPLOYMENT_CLI) helm-down --catalog "$(DEPLOYMENT_CATALOG)" --overlay "$(DEPLOYMENT_OVERLAY)" --output "$(DEPLOYMENT_OUTPUT)"

deploy-rollout:
	$(DEPLOYMENT_CLI) rollout --catalog "$(DEPLOYMENT_CATALOG)" --overlay "$(DEPLOYMENT_OVERLAY)" --output "$(DEPLOYMENT_OUTPUT)" --target "$(DEPLOYMENT_TARGET)" --service "$(DEPLOYMENT_SERVICE)"

check: check-policy check-licenses format-check lint typecheck test package
