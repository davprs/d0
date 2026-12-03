# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

.DEFAULT_GOAL := check
BASE_REF ?= origin/main
REPO ?= davprs/d0
PR_NUMBER ?=
HEAD_SHA ?=

.PHONY: setup format format-check lint typecheck test package check-policy check-licenses check-dco check-review check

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

check: check-policy check-licenses format-check lint typecheck test package
