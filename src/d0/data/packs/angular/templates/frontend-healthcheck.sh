#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
scheme=http
host="127.0.0.1:8080"
if [ "${D0_TLS_ENABLED:-false}" = true ]; then scheme=https; fi
if [ -n "${D0_PUBLIC_ORIGINS:-}" ]; then
  origin=$(printf '%s' "$D0_PUBLIC_ORIGINS" | sed -n 's/^\["\([^"]*\)".*$/\1/p')
  if [ -n "$origin" ]; then
    host=${origin#*://}
    host=${host%%/*}
  fi
fi
path=${1:-/healthz}
exec wget --no-check-certificate --header="Host: $host" -q -O /dev/null "$scheme://127.0.0.1:8080$path"
