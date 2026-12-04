# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Generated frontend security, artifact-budget, and evidence regressions."""

import os
import shutil
import subprocess
from pathlib import Path

import yaml
from conftest import write_profile

from d0.generator import generate_project


def test_artifact_budget_rejects_locale_total_theme_and_identity_regressions() -> None:
    script = (
        Path(__file__).parent.parent
        / "src/d0/data/packs/angular/templates/check-artifacts.test.mjs"
    )
    node = shutil.which("node")
    assert node is not None
    completed = subprocess.run(  # noqa: S603 - repository-owned script with fixed Node executable
        [node, str(script)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "locale-only" in completed.stdout


def test_acceptance_frontend_propagates_a_unique_typed_runtime_overlay(tmp_path: Path) -> None:
    result = generate_project(
        write_profile(
            tmp_path / "profile.yaml",
            ["angular-static", "ui-primeng"],
            name="acceptance-fixture",
        ),
        tmp_path / "project",
    )
    root = result.destination
    commands = tmp_path / "commands"
    commands.mkdir()
    log = tmp_path / "make-environment"
    (commands / "make").write_text(
        """#!/bin/sh
{
  printf 'project=%s\\n' \"$COMPOSE_PROJECT_NAME\"
  printf 'overlay=%s\\n' \"${D0_RUNTIME_OVERLAY:-}\"
} > \"$D0_TEST_MAKE_ENVIRONMENT\"
exit 23
"""
    )
    (commands / "make").chmod(0o755)
    environment = os.environ.copy()
    environment["PATH"] = f"{commands}:{environment['PATH']}"
    environment["D0_TEST_MAKE_ENVIRONMENT"] = str(log)
    completed = subprocess.run(
        ["/bin/sh", "scripts/acceptance-frontend.sh"],
        cwd=root,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 23, completed.stdout + completed.stderr
    values = dict(line.split("=", 1) for line in log.read_text().splitlines())
    namespace = values["project"]
    assert namespace.startswith("acceptance-fixture-")
    overlay_path = Path(values["overlay"])
    overlay = yaml.safe_load(overlay_path.read_text())
    assert overlay["namespace"] == namespace
    assert overlay["release"] == namespace
    assert overlay["images"]["api"] == f"{namespace}-api:{namespace}"
    assert overlay["images"]["frontend"] == f"{namespace}-frontend:{namespace}"


def test_browser_dependencies_stay_off_the_host_and_evidence_is_owned(
    tmp_path: Path,
) -> None:
    result = generate_project(
        write_profile(tmp_path / "profile.yaml", ["angular-static", "ui-primeng"]),
        tmp_path / "project",
    )
    script = (result.destination / "scripts/browser-test.sh").read_text()
    assert '--volume "$PWD/frontend:/source:ro"' in script
    assert "--volume /work" in script
    assert "--volume /work/node_modules" in script
    assert '--env D0_HOST_UID="$(id -u)"' in script
    assert '--env D0_HOST_GID="$(id -g)"' in script
    assert "trap finish EXIT" in script
    assert 'chown -R "$D0_HOST_UID:$D0_HOST_GID" /evidence' in script
    assert "cp -a /source/. /work/" in script
    assert "result=$?" in script
    assert 'exit "$result"' in script
    assert "Could not restore browser evidence ownership" in script


def test_exhaustive_python_checks_have_a_measured_ci_timeout() -> None:
    workflow = yaml.safe_load(
        (Path(__file__).parent.parent / ".github/workflows/ci.yml").read_text()
    )
    assert workflow["jobs"]["check"]["timeout-minutes"] == 45


def test_generated_frontends_expose_hardened_runtime_and_live_evidence(tmp_path: Path) -> None:
    for rendering in ("angular-static", "angular-ssr"):
        result = generate_project(
            write_profile(
                tmp_path / f"{rendering}.yaml",
                [rendering, "locale-de", "locale-it", "theme", "ui-primeng"],
                name=f"sample-{rendering}",
            ),
            tmp_path / rendering,
        )
        root = result.destination
        assert (root / "scripts/acceptance-frontend.sh").is_file()
        assert (root / "scripts/exposure-test.sh").is_file()
        assert (root / "scripts/acceptance-exposure.sh").is_file()
        assert (root / "scripts/browser-test.sh").is_file()
        assert (root / "frontend/scripts/check-artifacts.test.mjs").is_file()
        acceptance = (root / "scripts/acceptance-frontend.sh").read_text()
        assert "COMPOSE_PROJECT_NAME" in acceptance
        assert "up --detach --wait --wait-timeout 120" in acceptance
        assert "down --remove-orphans --volumes" not in acceptance
        assert "d0.acceptance.runtime preflight" in acceptance
        assert "d0.acceptance.runtime verify" in acceptance
        assert "d0.acceptance.runtime cleanup" in acceptance
        exposure = (root / "scripts/acceptance-exposure.sh").read_text()
        assert "compose['networks']['edge'].get('name', f'{project}_edge')" in exposure
        assert 'probe.bind(("127.0.0.1", 0))' in exposure
        assert '--overlay "$D0_RUNTIME_OVERLAY"' in exposure
        assert "deploy/overlays/local.yaml" not in exposure
        assert "8443" not in exposure
        assert "chmod 0444 tls.crt tls.key" in exposure
        assert "network['IPAM']['Config']" in exposure
        assert "(work / 'allowlist').write_text" in exposure
        exposure_test = (root / "scripts/exposure-test.sh").read_text()
        assert '--network "$D0_TEST_EDGE_NETWORK"' in exposure_test
        host_rejection = 403 if rendering == "angular-ssr" else 421
        assert f'test "$status" = {host_rejection}\n' in exposure_test
        assert exposure_test.count('test "$status" = 403\n') == (
            2 if rendering == "angular-ssr" else 1
        )
        compose_test = (root / "scripts/compose-test.sh").read_text()
        assert compose_test.count(f'Host: attacker.test\' "$base/")" = {host_rejection}\n') == 2
        kubernetes_test = (root / "scripts/kubernetes-test.sh").read_text()
        assert f'-H \'Host: attacker.test\' "$base/")\ntest "$status" = {host_rejection}\n' in (
            kubernetes_test
        )
        if rendering == "angular-static":
            assert 'assert " 421 "' in compose_test
            assert '"$redirect_base/redirect-check"' in kubernetes_test
            assert "static_root=/usr/share/nginx/html" in kubernetes_test
        else:
            assert '("frontend", 8081)' not in compose_test
            assert '"$redirect_base/redirect-check"' not in kubernetes_test
            assert "static_root=/app/dist/frontend/browser" in kubernetes_test
        browser = (root / "frontend/tests/browser.spec.ts").read_text()
        assert "Shift+Tab" in browser
        assert "de;q=0,it;q=0,*;q=0" in browser
        assert "await expect(opener).toBeFocused()" in browser
        if rendering == "angular-static":
            assert "main-abcdefghXjs" in browser
        home = (root / "frontend/src/app/home.ts").read_text()
        assert "this.openDialogButton?.focus()" in home
        button = (root / "frontend/src/app/ui-button.ts").read_text()
        assert "focus(): void" in button
        assert "this.button?.nativeElement.focus()" in button
        dockerfile = (root / "docker/frontend.Dockerfile").read_text()
        assert "npm run test:artifacts" in dockerfile
        catalog = (root / "deploy/catalog.yaml").read_text()
        assert "http://127.0.0.1:8080/healthz" not in catalog
        if rendering == "angular-static":
            assert "nginx-module-njs=" in dockerfile
            nginx = (root / "docker/nginx.conf").read_text()
            assert "js_set $d0_access_denied d0.denied" in nginx
            assert "if ($d0_access_denied) { return 403; }" in nginx
            assert "js_access" not in nginx
            assert "listen 8080 $D0_TLS_LISTEN" in nginx
            assert "$D0_TLS_CERTIFICATE_DIRECTIVES" in nginx
            assert '"~*-[a-z0-9]{8}\\.(?:js|css' in nginx
            assert (root / "docker/nginx.js").is_file()
        else:
            server = (root / "frontend/src/server.ts").read_text()
            assert "createHttpsServer" in server
            assert "clientNetworks.check(address)" in server
            assert "allowedOrigins.has(origin)" in server
            assert "loadNetworks('D0_TRUSTED_PROXIES')" in server
            assert "trustedProxyNetworks.check(remote)" in server
            assert "for (let index = values.length - 1; index >= 0; index -= 1)" in server
            assert "res.setHeader('Vary', 'Accept-Language')" in server
            assert "fingerprinted ? 'public, max-age=31536000, immutable' : 'no-cache'" in server
            assert (root / "frontend/scripts/healthcheck.mjs").is_file()
