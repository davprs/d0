#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
owns_project=false
if [ -z "${COMPOSE_PROJECT_NAME:-}" ]; then
  COMPOSE_PROJECT_NAME="acceptance-fixture-$(python -c 'import uuid; print(uuid.uuid4().hex[:12])')"
  export COMPOSE_PROJECT_NAME
  owns_project=true
fi
if [ -n "${D0_ARTIFACT_DIR:-}" ]; then
  mkdir -p "$D0_ARTIFACT_DIR"
  export D0_BROWSER_EVIDENCE="$D0_ARTIFACT_DIR"
fi
cleanup() {
  if [ -f compose.yaml ]; then
    if [ "$owns_project" = true ]; then
      docker compose -f compose.yaml down --remove-orphans --volumes
    else
      docker compose -f compose.yaml down --remove-orphans
    fi
  fi
}
trap cleanup EXIT HUP INT TERM
make build
docker compose -f compose.yaml up --detach --wait --wait-timeout 120 --remove-orphans
if [ -n "${D0_ARTIFACT_DIR:-}" ]; then
  # Retain build identity and budgets even if a later service/browser check fails.
  docker compose -f compose.yaml cp \
    frontend:/d0-evidence/frontend-build.json "$D0_ARTIFACT_DIR/frontend-build.json"
fi
make smoke
make browser-test
sh scripts/acceptance-exposure.sh
echo 'Canonical production build, real Compose services, HTTPS exposure, smoke checks, and all browser engines passed.'
