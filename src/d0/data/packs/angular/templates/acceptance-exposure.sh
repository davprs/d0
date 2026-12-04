#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
work=$(mktemp -d "${TMPDIR:-/tmp}/d0-exposure.XXXXXX")
project=${COMPOSE_PROJECT_NAME:-$(python -c 'import yaml; print(yaml.safe_load(open("compose.yaml"))["name"])')}
restore() {
  docker compose -f compose.yaml up --detach --no-deps --force-recreate frontend >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap restore EXIT HUP INT TERM
https_port=$(python -c 'import socket; probe = socket.socket(); probe.bind(("127.0.0.1", 0)); print(probe.getsockname()[1]); probe.close()')

docker run --rm --volume "$work:/work" --workdir /work \
  mcr.microsoft.com/playwright:v{{ dependencies["playwright-image"] }} \
  sh -c 'set -eu
openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
  -keyout ca.key -out ca.crt -subj /CN=d0-acceptance-ca
openssl req -newkey rsa:2048 -nodes \
  -keyout tls.key -out tls.csr -subj /CN=d0.test \
  -addext subjectAltName=DNS:d0.test
openssl x509 -req -in tls.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -out tls.crt -days 1 -copy_extensions copy
chmod 0444 tls.crt tls.key'

python - "$work" "$project" "$https_port" <<'PY'
from pathlib import Path
import json
import subprocess
import sys
import yaml

work = Path(sys.argv[1])
project = sys.argv[2]
port = int(sys.argv[3])
compose = yaml.safe_load(Path('compose.yaml').read_text())
network_name = compose['networks']['edge'].get('name', f'{project}_edge')
(work / 'edge-network').write_text(network_name)
network = json.loads(subprocess.check_output(
    ['docker', 'network', 'inspect', network_name], text=True,
))[0]
allowlist = ['127.0.0.1/32', '::1/128']
for config in network['IPAM']['Config']:
    gateway = config.get('Gateway')
    if gateway:
        # Published-port requests arrive from the gateway; other containers do not.
        allowlist.append(f'{gateway}/{128 if ":" in gateway else 32}')
overlay = yaml.safe_load(Path('deploy/overlays/local.yaml').read_text())
overlay['public_origins'] = [f'https://d0.test:{port}']
overlay['tls'] = {
    'enabled': True,
    'verify': True,
    'certificate_secret': 'local-acceptance-frontend-tls',
}
overlay['exposures']['frontend'].update({
    'host': '127.0.0.1',
    'port': port,
    'allowlist': allowlist,
})
overlay['rollout_revision'] = 'acceptance-https-1'
(work / 'overlay.yaml').write_text(yaml.safe_dump(overlay, sort_keys=False))
PY
python -m d0.deployment setup \
  --catalog deploy/catalog.yaml --overlay "$work/overlay.yaml" --output "$work/rendered"
python - "$work" "$PWD" <<'PY'
from pathlib import Path
import sys
import yaml

work = Path(sys.argv[1])
root = Path(sys.argv[2])
path = work / 'rendered/compose.yaml'
document = yaml.safe_load(path.read_text())
for secret in document.get('secrets', {}).values():
    if 'file' in secret:
        secret['file'] = str(root / secret['file'])
document['secrets']['_d0_tls_certificate'] = {'file': str(work / 'tls.crt')}
document['secrets']['_d0_tls_private_key'] = {'file': str(work / 'tls.key')}
path.write_text(yaml.safe_dump(document, sort_keys=False))
PY

docker compose --project-name "$project" --file "$work/rendered/compose.yaml" \
  up --detach --no-deps --force-recreate frontend
D0_TEST_ORIGIN="https://d0.test:$https_port" \
D0_TEST_HOST=d0.test \
D0_TEST_PORT="$https_port" \
D0_TEST_CA_CERT="$work/ca.crt" \
D0_TEST_EDGE_NETWORK="$(cat "$work/edge-network")" \
  sh scripts/exposure-test.sh
