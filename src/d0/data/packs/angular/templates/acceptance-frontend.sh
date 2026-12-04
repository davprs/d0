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
D0_RUNTIME_NAMESPACE="$COMPOSE_PROJECT_NAME"
D0_RUNTIME_DIR="$PWD/.runtime/acceptance/$COMPOSE_PROJECT_NAME"
D0_RUNTIME_OVERLAY="$D0_RUNTIME_DIR/local.yaml"
export D0_RUNTIME_NAMESPACE D0_RUNTIME_OVERLAY
http_port=${HTTP_PORT:-$(python -c 'import socket; probe = socket.socket(); probe.bind(("127.0.0.1", 0)); print(probe.getsockname()[1]); probe.close()')}
HTTP_PORT="$http_port"
BASE_URL=${BASE_URL:-"http://127.0.0.1:$http_port"}
export HTTP_PORT BASE_URL
python -m d0.acceptance.runtime create \
  --overlay deploy/overlays/local.yaml \
  --namespace "$D0_RUNTIME_NAMESPACE" \
  --http-port "$http_port" \
  --output "$D0_RUNTIME_OVERLAY"
if [ -n "${D0_ARTIFACT_DIR:-}" ]; then
  mkdir -p "$D0_ARTIFACT_DIR"
  export D0_BROWSER_EVIDENCE="$D0_ARTIFACT_DIR"
fi
cleanup() {
  status=$?
  trap - EXIT HUP INT TERM
  cleanup_status=0
  set +e
  if [ -f "$D0_RUNTIME_DIR/resources.json" ]; then
    if [ "$owns_project" = true ]; then
      python -m d0.acceptance.runtime cleanup \
        --compose compose.yaml --state "$D0_RUNTIME_DIR/resources.json" --owned-run
    else
      python -m d0.acceptance.runtime cleanup \
        --compose compose.yaml --state "$D0_RUNTIME_DIR/resources.json"
    fi
    cleanup_status=$?
  fi
  if [ "$status" -eq 0 ] && [ "$cleanup_status" -eq 0 ]; then
    rm -rf "$D0_RUNTIME_DIR"
    echo 'Canonical production build, real Compose services, HTTPS exposure, smoke checks, and all browser engines passed.'
  fi
  if [ "$status" -eq 0 ] && [ "$cleanup_status" -ne 0 ]; then
    status=$cleanup_status
  fi
  exit "$status"
}
trap cleanup EXIT HUP INT TERM
make build
python -m d0.acceptance.runtime preflight \
  --compose compose.yaml --state "$D0_RUNTIME_DIR/resources.json"
docker compose --project-name "$D0_RUNTIME_NAMESPACE" -f compose.yaml \
  up --detach --wait --wait-timeout 120 --remove-orphans
python -m d0.acceptance.runtime verify \
  --compose compose.yaml --state "$D0_RUNTIME_DIR/resources.json"
if [ -n "${D0_ARTIFACT_DIR:-}" ]; then
  # Retain build identity and budgets even if a later service/browser check fails.
  docker compose -f compose.yaml cp \
    frontend:/d0-evidence/frontend-build.json "$D0_ARTIFACT_DIR/frontend-build.json"
fi
make smoke
make browser-test
sh scripts/acceptance-exposure.sh
