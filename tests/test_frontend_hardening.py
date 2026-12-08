# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Generated frontend security, artifact-budget, and evidence regressions."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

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
    assert "docker create --name" in script
    assert '--volume "$PWD/frontend:/source:ro"' not in script
    assert '--volume "$evidence:/evidence"' not in script
    assert "--volume /work" in script
    assert "--volume /work/node_modules" in script
    assert "--volume /evidence" in script
    assert '--env D0_HOST_UID="$(id -u)"' in script
    assert '--env D0_HOST_GID="$(id -g)"' in script
    assert "trap finish EXIT" in script
    assert 'chown -R "$D0_HOST_UID:$D0_HOST_GID" /evidence' in script
    assert 'docker cp "$PWD/frontend/." "$container:/source"' in script
    assert 'docker cp "$container:/evidence/." "$evidence/"' in script
    assert "docker start --attach" in script
    assert 'docker rm -fv "$container"' in script
    assert "cp -a /source/. /work/" in script
    assert "result=$?" in script
    assert 'exit "$result"' in script
    assert "Could not restore browser evidence ownership" in script
    assert "Could not recover browser evidence" in script


def test_native_variant_tailwind_tokens_and_locale_direction(tmp_path: Path) -> None:
    for ui in ("ui-zorro", "ui-primeng"):
        result = generate_project(
            write_profile(tmp_path / f"{ui}.yaml", ["angular-static", "tailwind", ui]),
            tmp_path / ui,
        )
        root = result.destination
        tailwind = (root / "frontend/src/tailwind.css").read_text()
        assert '@import "tailwindcss/utilities";' in tailwind
        assert '@import "tailwindcss";' not in tailwind
        assert '@import "tailwindcss/preflight";' not in tailwind
        assert '@import "tailwindcss/theme";' not in tailwind
        assert "--spacing: var(--d0-space-1);" in tailwind
        assert "@theme" not in tailwind
        styles = (root / "frontend/src/styles.css").read_text()
        for index in range(1, 7):
            assert f"--d0-space-{index}:" in styles
        home = (root / "frontend/src/app/home.css").read_text()
        assert "var(--d0-space-4)" in home
        index_html = (root / "frontend/src/index.html").read_text()
        assert '<html lang="en" dir="ltr"' in index_html
        browser = (root / "frontend/tests/browser.spec.ts").read_text()
        assert "expect(tokens.space).toBe('1rem')" in browser
        assert "expect(tokens.tailwind).toBe('.25rem')" in browser
        if ui == "ui-zorro":
            home_html = (root / "frontend/src/app/home.html").read_text()
            assert "#demoDialog" in home_html
            assert '(nzAfterOpen)="labelDialog()"' in home_html
            home_ts = (root / "frontend/src/app/home.ts").read_text()
            assert "this.dialog?.getElement()" in home_ts
            assert "dialog?.setAttribute('aria-label'" in home_ts
            unit = (root / "frontend/src/app/app.spec.ts").read_text()
            assert "gives the NG-ZORRO dialog its localized accessible name" in unit
            assert "expect(dialog?.getAttribute('aria-label')).toBe(" in unit


def test_browser_acceptance_covers_each_selected_locale(tmp_path: Path) -> None:
    metadata = {
        "it": ("Verifica disponibilità", "Questo percorso non esiste."),
        "de": ("Bereitschaft prüfen", "Diese Route existiert nicht."),
        "fr": ("Vérifier la disponibilité", "Cette route n'existe pas."),
        "es": ("Comprobar disponibilidad", "Esta ruta no existe."),
    }
    for selected, (check, missing) in metadata.items():
        result = generate_project(
            write_profile(
                tmp_path / f"{selected}.yaml",
                ["angular-ssr", f"locale-{selected}", "ui-primeng"],
                name=f"locale-{selected}",
            ),
            tmp_path / selected,
        )
        browser = (result.destination / "frontend/tests/browser.spec.ts").read_text()
        assert f"{selected} Accept-Language negotiation" in browser
        assert f"{selected} deep links, navigation" in browser
        assert check in browser
        assert missing in browser
        assert "expect(repeated.nonce).not.toBe(localized.nonce)" in browser
        for other in metadata.keys() - {selected}:
            assert f"{other} Accept-Language negotiation" not in browser
            assert (
                f"location = /{other}/"
                not in (result.destination / "docker/nginx.conf").read_text()
            )


def test_exhaustive_ci_shards_have_bounded_runs_and_one_complete_aggregation() -> None:
    workflow = yaml.safe_load(
        (Path(__file__).parent.parent / ".github/workflows/ci.yml").read_text()
    )
    jobs = workflow["jobs"]
    documentation = (Path(__file__).parent.parent / "docs/acceptance.md").read_text()
    assert "16 deterministic shards of 120 configurations" in documentation
    assert "merges all 16 trees" in documentation
    assert jobs["check"]["timeout-minutes"] == 45
    assert jobs["acceptance-canonical"]["timeout-minutes"] == 120
    generator = jobs["acceptance-generator"]
    assert generator["timeout-minutes"] == 180
    assert generator["strategy"]["fail-fast"] is False
    assert generator["strategy"]["matrix"]["shard"] == list(range(16))
    assert generator["name"].endswith("/16")
    assert jobs["acceptance"]["needs"] == ["acceptance-canonical", "acceptance-generator"]
    for job_name in ("acceptance-canonical", "acceptance-generator"):
        steps = jobs[job_name]["steps"]
        cluster = next(
            step for step in steps if step.get("name") == "Start Calico-enabled Kubernetes"
        )
        live = next(step for step in steps if "required live evidence" in step.get("name", ""))
        assert cluster["run"] == (
            "minikube start --driver=docker --container-runtime=docker --cni=calico --wait=all"
        )
        assert steps.index(cluster) < steps.index(live)
        if job_name == "acceptance-generator":
            assert "Run 120 exhaustive configurations" in live["name"]
            assert "ACCEPTANCE_SHARD_COUNT=16" in live["run"]
    downloads = [
        step["with"]
        for step in jobs["acceptance"]["steps"]
        if step.get("uses", "").startswith("actions/download-artifact@")
    ]
    assert downloads[1]["pattern"] == "generator-acceptance-*"
    assert downloads[1]["merge-multiple"] is True
    aggregate = jobs["acceptance"]["steps"][-2]["run"]
    assert aggregate.count("d0-acceptance aggregate") == 2
    assert "acceptance-generator-run" not in aggregate
    review = next(
        step
        for step in jobs["independent-review"]["steps"]
        if step.get("name") == "Verify current-head independent approval"
    )
    assert '--head-sha "${{ github.event.pull_request.head.sha }}"' in review["run"]
    assert "github.head_sha" not in review["run"]


def test_browser_waits_for_explicit_hydration_not_network_idle(tmp_path: Path) -> None:
    for rendering in ("angular-static", "angular-ssr"):
        result = generate_project(
            write_profile(
                tmp_path / f"{rendering}.yaml",
                [rendering, "ui-spartan"],
                name=f"hydration-{rendering}",
            ),
            tmp_path / rendering,
        )
        root = result.destination
        app = (root / "frontend/src/app/app.ts").read_text()
        unit = (root / "frontend/src/app/app.spec.ts").read_text()
        browser = (root / "frontend/tests/browser.spec.ts").read_text()
        config = (root / "frontend/playwright.config.ts").read_text()
        assert "afterNextRender" in app
        assert "data-application-ready" in app
        assert "data-application-ready" in unit
        assert "waitForLoadState('networkidle')" not in browser
        assert browser.count("toHaveAttribute('data-application-ready', 'true')") >= 2
        gated = browser.index("await page.waitForSelector('[data-hydration-probe]')")
        released = browser.index("release();")
        assert "not.toHaveAttribute('data-application-ready'" in browser[gated:released]
        assert config.count("retries: 0") == 1


def test_playwright_chromium_netlog_is_opt_in_and_excludes_sensitive_data(tmp_path: Path) -> None:
    result = generate_project(
        write_profile(
            tmp_path / "profile.yaml",
            ["angular-static", "ui-spartan"],
            name="chromium-netlog-config",
        ),
        tmp_path / "generated",
    )
    config = (result.destination / "frontend/playwright.config.ts").read_text()
    program = config.replace(
        "import { defineConfig } from '@playwright/test';",
        "const defineConfig = (value) => value;",
    ).replace("export default defineConfig", "const generatedConfig = defineConfig")
    program += "\nprocess.stdout.write(JSON.stringify(generatedConfig.projects));"
    node = shutil.which("node")
    assert node is not None

    def projects(environment: dict[str, str]) -> list[dict[str, Any]]:
        completed = subprocess.run(  # noqa: S603 - fixed Node evaluating generated config
            [node, "-e", program],
            check=True,
            capture_output=True,
            env=environment,
            text=True,
            timeout=30,
        )
        return json.loads(completed.stdout)

    disabled_environment = os.environ.copy()
    disabled_environment.pop("D0_PLAYWRIGHT_CHROMIUM_NET_LOG", None)
    disabled_environment.pop("CHROMIUM_PATH", None)
    disabled = projects(disabled_environment)
    assert disabled[0]["use"]["launchOptions"] == {}

    enabled_environment = disabled_environment.copy()
    enabled_environment["D0_PLAYWRIGHT_CHROMIUM_NET_LOG"] = "/evidence/chromium.json"
    enabled_environment["CHROMIUM_PATH"] = "/custom/chromium"
    enabled = projects(enabled_environment)
    assert enabled[0]["use"]["launchOptions"] == {
        "executablePath": "/custom/chromium",
        "args": [
            "--log-net-log=/evidence/chromium.json",
            "--net-log-capture-mode=ExcludeSensitive",
        ],
    }
    assert "launchOptions" not in enabled[1]["use"]
    assert "launchOptions" not in enabled[2]["use"]


def _assert_evidence_survives_cleanup(root: Path, script_name: str, tmp_path: Path) -> None:
    script = root.joinpath(script_name).read_text()
    prelude = script[: script.index("run_id=")]
    cleanup_start = script.index("cleanup() {")
    cleanup_end = script.index("\n}\n", cleanup_start) + 3
    cleanup = script[cleanup_start:cleanup_end]
    shell = shutil.which("sh")
    assert shell is not None
    for label, configured in (("default", None), ("relative", "relative-evidence")):
        work = tmp_path / f"{Path(script_name).stem}-{label}-work"
        project = work / "project"
        project.mkdir(parents=True)
        environment = os.environ.copy()
        environment.pop("D0_ARTIFACT_DIR", None)
        environment.update(TEST_WORK=str(work), TEST_PROJECT=str(project))
        if configured is not None:
            environment["D0_ARTIFACT_DIR"] = configured
        completed = subprocess.run(  # noqa: S603 - fixed shell executing generated cleanup
            [
                shell,
                "-c",
                prelude
                + "\nwork=$TEST_WORK\nproject=$TEST_PROJECT\ncreated=0\n"
                + "port_forward=\nremote_created=0\n"
                + cleanup
                + '\ntrap cleanup EXIT\ncd "$project"\n'
                + 'printf retained >"$artifact_root/retained"\n',
            ],
            cwd=root,
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert not work.exists()
        evidence = root / (configured or "frontend/artifacts")
        assert (evidence / "retained").read_text() == "retained"


def test_kubernetes_preflight_is_bounded_and_browser_traces_survive(tmp_path: Path) -> None:
    result = generate_project(
        write_profile(
            tmp_path / "profile.yaml",
            ["angular-static", "ui-spartan"],
            name="kubernetes-browser-evidence",
        ),
        tmp_path / "generated",
    )
    script = (result.destination / "scripts/kubernetes-test.sh").read_text()
    preflight = script[script.index("curl --fail") : script.index("npx playwright test")]
    assert "--retry 2 --retry-delay 1 --retry-all-errors" in preflight
    assert "--output=/tmp/playwright-output" in script
    assert "D0_PLAYWRIGHT_CHROMIUM_NET_LOG" in script
    assert "chromium-netlog.json" in script
    assert "d0-playwright-done" in script
    assert "d0-playwright-collected" in script
    assert "artifact_root=${D0_ARTIFACT_DIR:-$PWD/frontend/artifacts}" in script
    assert 'artifact_root=$(CDPATH= cd -- "$artifact_root" && pwd)' in script
    assert 'browser_evidence="$artifact_root/kubernetes-playwright-$run_id"' in script
    assert 'kubectl -n "$namespace" cp' in script
    _assert_evidence_survives_cleanup(result.destination, "scripts/kubernetes-test.sh", tmp_path)


def test_compose_browser_evidence_outlives_temporary_project(tmp_path: Path) -> None:
    result = generate_project(
        write_profile(
            tmp_path / "profile.yaml",
            ["angular-static", "ui-spartan"],
            name="compose-browser-evidence",
        ),
        tmp_path / "generated",
    )
    compose_test = (result.destination / "scripts/compose-test.sh").read_text()
    browser_test = (result.destination / "scripts/browser-test.sh").read_text()
    assert 'D0_PLAYWRIGHT_CHROMIUM_NET_LOG="/evidence/chromium-netlog.json"' in browser_test
    assert 'rm -f "$evidence/chromium-netlog.json"' in browser_test
    assert "artifact_root=${D0_ARTIFACT_DIR:-$PWD/frontend/artifacts}" in compose_test
    assert 'artifact_root=$(CDPATH= cd -- "$artifact_root" && pwd)' in compose_test
    retention = 'export D0_BROWSER_EVIDENCE="$artifact_root/compose-browser"'
    assert retention in compose_test
    assert compose_test.index(retention) < compose_test.index("make browser-test")
    _assert_evidence_survives_cleanup(result.destination, "scripts/compose-test.sh", tmp_path)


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
        assert 'test "$status" = 421\n' in exposure_test
        assert exposure_test.count('test "$status" = 403\n') == 1
        assert "Strict-Transport-Security: max-age=31536000" in exposure_test
        compose_test = (root / "scripts/compose-test.sh").read_text()
        health_path = " /healthz/ready" if rendering == "angular-ssr" else ""
        assert (
            f"exec -T frontend sh /usr/local/bin/d0-frontend-healthcheck{health_path}\n"
        ) in compose_test
        assert compose_test.count('Host: attacker.test\' "$base/")" = 421\n') == 2
        assert (
            "! grep -qi '^Strict-Transport-Security:' \"$work/unverified.headers\"" in compose_test
        )
        smoke = (root / "scripts/smoke.sh").read_text()
        assert "case \"$base\" in http://*) ! grep -qi '^Strict-Transport-Security:'" in smoke
        kubernetes_test = (root / "scripts/kubernetes-test.sh").read_text()
        assert '-H \'Host: attacker.test\' "$base/")\ntest "$status" = 421\n' in (kubernetes_test)
        assert 'assert " 421 "' in compose_test
        assert '"$redirect_base/redirect-check"' in kubernetes_test
        assert "static_root=/usr/share/nginx/html" in kubernetes_test
        assert "Strict-Transport-Security: max-age=31536000" in kubernetes_test
        browser = (root / "frontend/tests/browser.spec.ts").read_text()
        assert "Shift+Tab" in browser
        assert "it Accept-Language negotiation" in browser
        assert "de Accept-Language negotiation" in browser
        assert "await expect(opener).toBeFocused()" in browser
        assert "toHaveAttribute('dir', 'ltr')" in browser
        if rendering == "angular-static":
            assert "main-abcdefghXjs" in browser
        home = (root / "frontend/src/app/home.ts").read_text()
        assert "this.openDialogButton?.focus()" in home
        button = (root / "frontend/src/app/ui-button.ts").read_text()
        assert "focus(): void" in button
        assert "this.button?.nativeElement.focus()" in button
        dockerfile = (root / "docker/frontend.Dockerfile").read_text()
        assert "npm run test:artifacts" in dockerfile
        assert "nginx-module-njs=" in dockerfile
        catalog_text = (root / "deploy/catalog.yaml").read_text()
        assert "http://127.0.0.1:8080/healthz" not in catalog_text
        nginx = (root / "docker/nginx.conf").read_text()
        assert "js_set $d0_access_denied d0.denied" in nginx
        assert "if ($d0_access_denied) { return 403; }" in nginx
        assert "js_access" not in nginx
        assert "listen 8080 $D0_TLS_LISTEN" in nginx
        assert "$D0_TLS_CERTIFICATE_DIRECTIVES" in nginx
        assert 'add_header Strict-Transport-Security "$D0_HSTS" always;' in nginx
        assert '"~*-[a-z0-9]{8}\\.(?:js|css' in nginx
        nginx_js = (root / "docker/nginx.js").read_text()
        assert "(r.uri === '/healthz' || r.uri === '/healthz/ready') && loopback" in nginx_js
        health_access = (
            "      allow 127.0.0.1;\n"
            "      allow ::1;\n"
            "      $D0_EXPOSURE_ALLOW_RULES\n"
            "      deny all;\n"
        )
        assert nginx.count(health_access) == (2 if rendering == "angular-ssr" else 1)
        if rendering == "angular-static":
            assert "add_header Content-Security-Policy" in nginx
            assert "D0_SERVICE_FRONTEND_SSR_HOST" not in nginx
        else:
            assert "add_header Content-Security-Policy" not in nginx
            assert "D0_SERVICE_FRONTEND_SSR_HOST" in nginx
            for document_route in ("/", "/it/", "/de/"):
                assert f"location = {document_route} {{" in nginx
            assert "Only non-HTML files are static" in nginx
            assert "location = /healthz/ready" in nginx
            assert nginx.count("add_header Cache-Control $cache_control always;") == 1
            assert "Cache headers belong only to files actually served" in nginx
            assert "expectSsrDocument(await request.get('/main-abcdefgh.js'), 404)" in browser
            assert "expect(repeated.nonce).not.toBe(localized.nonce)" in browser
            server = (root / "frontend/src/server.ts").read_text()
            assert "createHttpsServer" not in server
            assert "express.static" not in server
            assert "app.use('/api'" not in server
            assert (
                "new AngularNodeAppEngine({ allowedHosts: ['127.0.0.1', 'localhost'] })" in server
            )
            assert "D0_PUBLIC_ORIGINS" not in server
            assert nginx.count("proxy_set_header Host 127.0.0.1;") == 6
            assert nginx.count("proxy_set_header X-Forwarded-Host $host;") == 5
            assert "res.setHeader('Vary', 'Accept-Language')" in server
            assert "res.setHeader('Cache-Control', 'no-store')" in server
            assert (root / "frontend/scripts/healthcheck.mjs").is_file()
            assert "AS frontend-ssr-runtime" in dockerfile
            catalog = yaml.safe_load(catalog_text)
            assert catalog["services"]["frontend"]["dependencies"]["services"] == [
                "api",
                "frontend-ssr",
            ]
            assert catalog["services"]["frontend-ssr"]["exposure"] == "internal"
            assert catalog["services"]["frontend-ssr"]["networks"] == ["backend"]
            assert catalog["services"]["frontend"]["health"]["readiness"]["test"][-1] == (
                "/healthz/ready"
            )
            assert len(catalog["services"]["frontend"]["health"]["liveness"]["test"]) == 3
