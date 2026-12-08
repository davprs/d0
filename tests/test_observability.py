# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Generated operational-telemetry and consent-gated product-analytics contracts."""

import subprocess
import sys
from pathlib import Path

import yaml
from conftest import write_profile
from jinja2.sandbox import SandboxedEnvironment

from d0.catalog import Release
from d0.deployment import load_catalog, load_overlay, render_compose, validate_overlay
from d0.generator import _render_merge_value, generate_project
from d0.profile import load_profile


def generate(tmp_path: Path, modules: list[str], name: str = "telemetry"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    return generate_project(
        write_profile(tmp_path / "d0.yaml", modules, name=name), tmp_path / "project"
    )


def render_core_template(source: str, modules: list[str]) -> str:
    environment = SandboxedEnvironment(
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = Release.bundled().templates[("core", f"templates/{source}")]
    return environment.from_string(template).render(
        project={"name": "telemetry"}, modules=modules, dependencies={}
    )


def test_grafana_dependency_closure_and_telemetry_is_fully_pruned(tmp_path: Path) -> None:
    resolved = Release.bundled().normalize(
        load_profile(write_profile(tmp_path / "grafana.yaml", ["grafana"]))
    )
    assert "prometheus" in resolved.modules
    assert resolved.dependencies["grafana-image"] == "13.3.2"

    result = generate(tmp_path, [])
    root = result.destination
    assert not (root / "observability").exists()
    assert not (root / "scripts/matomo").exists()
    assert not (root / "scripts/verify_static_response.py").exists()
    for path in (
        root / "compose.yaml",
        root / "deploy/overlays/local.yaml",
        root / "NOTICE",
        root / "Makefile",
    ):
        content = path.read_text()
        for absent in ("prometheus", "grafana", "matomo", "blackbox", "observability"):
            assert absent not in content
    assert not (root / "frontend/src/app/analytics.ts").exists()
    assert "matomo" not in (root / "docker/nginx.conf").read_text().lower()
    for path in (
        root / "compose.yaml",
        root / "docker/nginx.js",
        root / "frontend/src/app/app.css",
        root / "scripts/smoke.sh",
        root / "scripts/kubernetes-test.sh",
    ):
        content = path.read_text().lower()
        assert "matomo" not in content, path
        assert "verify_static_response" not in content, path
    assert "D0_SERVICE_MATOMO_HOST" not in (root / "compose.yaml").read_text()


def test_catalog_conditions_support_adaptive_credentials(tmp_path: Path) -> None:
    release = Release.bundled()
    resolved = release.normalize(
        load_profile(write_profile(tmp_path / "conditional.yaml", ["grafana"]))
    )
    environment = SandboxedEnvironment()
    secret_refs = next(
        merge.value["services"]["grafana"]["secret_refs"]
        for merge in release.packs["grafana"].merges
        if merge.target == "deploy/catalog.yaml"
    )
    assert _render_merge_value(secret_refs, environment=environment, profile=resolved) == [
        "grafana-secret-key",
        "grafana-admin",
    ]
    with_auth = resolved.model_copy(update={"modules": [*resolved.modules, "auth"]})
    assert _render_merge_value(secret_refs, environment=environment, profile=with_auth) == [
        "grafana-secret-key",
        "grafana-oauth",
    ]


def test_observability_module_admission_declares_sbom_and_scan_evidence() -> None:
    release = Release.bundled()
    for module in ("prometheus", "grafana", "matomo"):
        documentation = next(
            merge.value
            for merge in release.packs[module].merges
            if merge.target == "docs/modules.md"
        )
        assert "SBOM" in documentation
        assert "Trivy" in documentation
        assert "digest-bound" in documentation


def test_grafana_secret_key_is_independent_and_threaded_through_both_auth_modes(
    tmp_path: Path,
) -> None:
    root = generate(tmp_path, ["grafana"]).destination
    local = yaml.safe_load((root / "deploy/overlays/local.yaml").read_text())
    production = yaml.safe_load((root / "deploy/overlays/production.example.yaml").read_text())
    for overlay in (local, production):
        assert "grafana-secret-key" in overlay["secrets"]
        assert "grafana-admin" in overlay["secrets"]
        assert "grafana-oauth" not in overlay["secrets"]
    compose = yaml.safe_load((root / "compose.yaml").read_text())
    grafana_environment = compose["services"]["grafana"]["environment"]
    assert "D0_SECRET_GRAFANA_SECRET_KEY_FILE" in grafana_environment
    secret_names = {
        document["metadata"]["name"]
        for document in yaml.safe_load_all(
            (root / "deploy/production-secret.example.yaml").read_text()
        )
    }
    assert "production-grafana-secret-key" in secret_names
    assert "production-grafana-admin" in secret_names
    assert "production-grafana-oauth" not in secret_names

    setup = (root / "scripts/setup.sh").read_text()
    assert "write_secret grafana-secret-key\n" in setup
    assert "write_secret grafana-admin\n" in setup
    assert "write_secret grafana-oauth\n" not in setup
    for script in ("compose-test.sh", "kubernetes-test.sh"):
        content = (root / "scripts" / script).read_text()
        assert '"grafana-secret-key": "grafana-secret-key:' in content
        assert " grafana-secret-key grafana-admin" in content
        assert " grafana-oauth" not in content

    auth_modules = ["core", "grafana", "auth"]
    for source in (
        "setup.sh.j2",
        "local.yaml",
        "production.example.yaml",
        "secrets-example.yaml",
        "compose-test.sh.j2",
        "kubernetes-test.sh.j2",
        "Makefile.j2",
    ):
        content = render_core_template(source, auth_modules)
        assert "grafana-secret-key" in content, source
        assert "grafana-oauth" in content, source
        assert "grafana-admin" not in content, source

    for source in ("local.yaml", "production.example.yaml"):
        overlay = yaml.safe_load(render_core_template(source, auth_modules))
        assert "grafana-secret-key" in overlay["secrets"]
        assert "grafana-oauth" in overlay["secrets"]
        assert "grafana-admin" not in overlay["secrets"]


def test_grafana_renderer_validates_every_supplied_secret_without_leaking_values(
    tmp_path: Path,
) -> None:
    root = generate(tmp_path / "project", ["grafana"]).destination
    script = (root / "observability/render-grafana.sh").read_text()
    assert "export GF_SECURITY_SECRET_KEY\n" in script
    assert "export GF_SECURITY_ADMIN_PASSWORD\n" in script
    assert "export GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET\n" in script
    target = tmp_path / "datasource.yml"
    Path(f"{target}.template").write_text("url: http://$D0_SERVICE_PROMETHEUS_HOST:9090\n")
    grafana_ini = tmp_path / "grafana.ini"
    grafana_ini.write_text(
        "auth_url = $__env{D0_AUTH_ISSUER}/protocol/openid-connect/auth\n"
        "token_url = http://$D0_SERVICE_KEYCLOAK_HOST:8080$D0_AUTH_ISSUER_PATH/token\n"
        "api_url = http://$D0_SERVICE_KEYCLOAK_HOST:8080$D0_AUTH_ISSUER_PATH/userinfo\n"
    )
    script = script.replace("/etc/grafana/provisioning/datasources/d0.yml", str(target))
    script = script.replace("/etc/grafana/grafana.ini", str(tmp_path / "grafana.ini"))
    script = script.replace("exec /run.sh", "exit 0")
    executable = tmp_path / "render-grafana.sh"
    executable.write_text(script)

    secrets = {
        "grafana-secret-key": tmp_path / "secret-key",
        "grafana-admin": tmp_path / "admin",
        "grafana-oauth": tmp_path / "oauth",
    }
    sentinels = {name: f"do-not-print-{name}" for name in secrets}
    variables = {
        "grafana-secret-key": "D0_SECRET_GRAFANA_SECRET_KEY_FILE",
        "grafana-admin": "D0_SECRET_GRAFANA_ADMIN_FILE",
        "grafana-oauth": "D0_SECRET_GRAFANA_OAUTH_FILE",
    }
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "D0_SERVICE_KEYCLOAK_HOST": "keycloak.internal",
        "D0_SERVICE_PROMETHEUS_HOST": "prometheus.internal",
        "D0_AUTH_ISSUER": "https://identity.example.test/auth/realms/other-realm",
        **{variable: str(secrets[name]) for name, variable in variables.items()},
    }
    for invalid_name, path in secrets.items():
        for invalid_value in ("", " \t\n"):
            for name, secret in secrets.items():
                secret.write_text(sentinels[name] + "\n")
            path.write_text(invalid_value)
            completed = subprocess.run(  # noqa: S603 - generated entrypoint under test
                ["/bin/sh", str(executable)],
                check=False,
                capture_output=True,
                text=True,
                env=environment,
            )
            assert completed.returncode != 0, (invalid_name, invalid_value)
            assert "nonempty and not whitespace-only" in completed.stderr
            for name, sentinel in sentinels.items():
                if name != invalid_name:
                    assert sentinel not in completed.stdout
                    assert sentinel not in completed.stderr

    for name, secret in secrets.items():
        secret.write_text(sentinels[name] + "\n")
    completed = subprocess.run(  # noqa: S603 - generated entrypoint under test
        ["/bin/sh", str(executable)],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == ""
    assert completed.stderr == ""
    assert target.read_text() == "url: http://prometheus.internal:9090\n"
    rendered_ini = grafana_ini.read_text()
    assert (
        "token_url = http://keycloak.internal:8080/auth/realms/other-realm/token\n" in rendered_ini
    )
    assert (
        "api_url = http://keycloak.internal:8080/auth/realms/other-realm/userinfo\n" in rendered_ini
    )
    assert "D0_AUTH_ISSUER_PATH" not in rendered_ini


def test_makefile_conditionally_declares_telemetry_phony_targets_and_grafana_admin() -> None:
    pruned = render_core_template("Makefile.j2", ["core"])
    for absent in ("observability", "grafana", "matomo", "blackbox"):
        assert absent not in pruned

    without_auth = render_core_template("Makefile.j2", ["core", "prometheus", "grafana", "matomo"])
    assert "\n.PHONY: observability-test\n" in without_auth
    assert (
        "\n.PHONY: matomo-archive matomo-retention matomo-backup matomo-operations-test\n"
        in without_auth
    )
    assert "local-grafana-secret-key" in without_auth
    assert "local-grafana-admin" in without_auth
    assert "local-grafana-oauth" not in without_auth

    with_auth = render_core_template("Makefile.j2", ["core", "grafana", "auth"])
    assert "local-grafana-secret-key" in with_auth
    assert "local-grafana-admin" not in with_auth
    assert "local-grafana-oauth" in with_auth


def test_prometheus_and_grafana_have_bounded_targets_retention_and_provisioning(
    tmp_path: Path,
) -> None:
    result = generate(tmp_path, ["prometheus", "grafana", "angular-ssr", "matomo"])
    root = result.destination
    compose = yaml.safe_load((root / "compose.yaml").read_text())
    for service in ("prometheus", "grafana", "blackbox"):
        assert service in compose["services"]
        assert not compose["services"][service].get("ports")
        assert "command" not in compose["services"][service]
    assert (
        'ENTRYPOINT ["/usr/local/bin/d0-render-prometheus"]'
        in (root / "docker/prometheus.Dockerfile").read_text()
    )
    assert (
        'ENTRYPOINT ["/usr/local/bin/d0-render-grafana"]'
        in (root / "docker/grafana.Dockerfile").read_text()
    )

    prometheus = (root / "observability/prometheus.yml").read_text()
    for target in ("api", "postgres", "redis", "frontend", "frontend-ssr", "grafana"):
        assert target in prometheus
    for forbidden in ("password", "token_auth", "username", "query_string", "url__"):
        assert forbidden not in prometheus
    assert "source_labels: [__param_target]\n        target_label: instance" not in prometheus
    assert "replacement: '$1'" in prometheus
    assert "$D0_SERVICE_MATOMO_HOST:8080" in prometheus
    assert "$D0_SERVICE_MATOMO_HOST:80\n" not in prometheus
    assert "$D0_SERVICE_FRONTEND_HOST:8081" not in prometheus
    assert "$D0_SERVICE_FRONTEND_HOST:8080" in prometheus
    scrape_jobs = {job["job_name"]: job for job in yaml.safe_load(prometheus)["scrape_configs"]}
    retained_families = {
        "d0-api": "d0_http_requests_total|d0_api_cpu_seconds_total",
        "prometheus": "prometheus_tsdb_head_series",
        "grafana": "grafana_info",
        "matomo-operations": "d0_matomo_operation_last_success_timestamp_seconds",
        "d0-http-probes": "probe_success",
        "d0-tcp-probes": "probe_success",
    }
    assert set(scrape_jobs) == set(retained_families)
    for name, family in retained_families.items():
        assert scrape_jobs[name]["metric_relabel_configs"][0] == {
            "source_labels": ["__name__"],
            "regex": family,
            "action": "keep",
        }
    documentation = (root / "docs/modules.md").read_text()
    for family in (
        "prometheus_tsdb_head_series",
        "grafana_info",
        "scrape_samples_post_metric_relabeling",
        "ALERTS_FOR_STATE",
    ):
        assert f"`{family}`" in documentation

    rules = (root / "observability/rules.yml").read_text()
    parsed_rules = yaml.safe_load(rules)
    assert parsed_rules["groups"][0]["rules"][1]["for"] == "10s"
    assert "D0TargetDown" in rules
    assert "D0HttpFailures" in rules
    assert "D0ApiCpuSaturation" in rules
    assert "D0PrometheusCardinalitySaturation" in rules
    assert 'absent(up{job="prometheus"})' in rules
    for operation in ("archive", "retention", "backup"):
        marker = f'operation_last_success_timestamp_seconds{{operation="{operation}"}}'
        assert rules.count(marker) == 2
    rule_tests = yaml.safe_load((root / "observability/rules.test.yml").read_text())
    tested_alerts = {
        case["alertname"]: 0 for group in rule_tests["tests"] for case in group["alert_rule_test"]
    }
    for group in rule_tests["tests"]:
        for case in group["alert_rule_test"]:
            tested_alerts[case["alertname"]] += 1
    assert tested_alerts == {
        "D0TargetDown": 2,
        "D0ScrapeMissing": 2,
        "D0HttpFailures": 2,
        "D0ApiCpuSaturation": 2,
        "D0PrometheusCardinalitySaturation": 2,
        "D0MatomoOperationMissed": 2,
        "D0MatomoOperationAbsent": 2,
    }
    assert "promtool test rules" in (root / "scripts/observability-test.sh").read_text()
    assert "promtool test rules" in (root / "scripts/kubernetes-observability-test.sh").read_text()
    dashboard = (root / "observability/dashboards/application.json").read_text()
    assert "d0_http_requests_total" in dashboard
    assert "probe_success" in dashboard
    datasource = (root / "observability/datasource.yml").read_text()
    assert "D0_SERVICE_PROMETHEUS_HOST" in datasource
    grafana = (root / "observability/grafana.ini").read_text()
    assert "enabled = false" in grafana
    assert "allowUiUpdates: false" in (root / "observability/dashboard-provider.yml").read_text()

    local = yaml.safe_load((root / "deploy/overlays/local.yaml").read_text())
    assert local["config"]["PROMETHEUS_RETENTION_TIME"] == "15d"
    assert local["config"]["PROMETHEUS_RETENTION_SIZE"] == "10GB"
    catalog = yaml.safe_load((root / "deploy/catalog.yaml").read_text())
    assert catalog["volumes"]["prometheus-data"]["retained"] is True
    assert catalog["volumes"]["grafana-data"]["retained"] is True
    assert catalog["replica_constraints"]["prometheus-api-singleton"] == {
        "module": "prometheus",
        "service": "api",
        "replicas": 1,
        "reason": "Prometheus requires exactly one API replica for coherent bounded metrics",
    }

    gunicorn = (root / "docker/gunicorn.conf.py").read_text()
    assert gunicorn.index('os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR"') < gunicorn.index(
        "from prometheus_client import multiprocess"
    )
    application = (root / "src/app/application.py").read_text()
    assert 'multiprocess_mode="livesum"' in application
    assert "resource.getrusage" in application
    assert "process_cpu_seconds_total" not in rules
    for script in ("observability-test.sh", "kubernetes-observability-test.sh"):
        operations = (root / "scripts" / script).read_text()
        assert "sum(d0_api_cpu_seconds_total" in operations
        assert operations.count('job=~"d0-(http|tcp)-probes"') == 2
        assert "D0TargetDown did not fire for every retained blackbox scrape job" in operations
        assert 'awk "\\$1 ~ /^HTTP\\\\// {code=' in operations
        assert 'awk "/HTTP\\//' not in operations
        assert "metric-families.json" in operations
        assert "metric-series.json" in operations
        assert '"scrape_samples_post_metric_relabeling"' in operations
    assert (
        'D0_OBSERVABILITY_EVIDENCE="$artifact_root/compose-observability"'
        in (root / "scripts/compose-test.sh").read_text()
    )
    deployment = load_catalog(root / "deploy/catalog.yaml")
    overlay = load_overlay(root / "deploy/overlays/local.yaml", expected="local")
    errors = validate_overlay(overlay.model_copy(update={"replicas": {"api": 2}}), deployment)
    assert "Prometheus requires exactly one API replica for coherent bounded metrics" in errors


def test_compose_metric_activity_replays_counter_reset_and_rejects_stale_samples(
    tmp_path: Path,
) -> None:
    root = generate(tmp_path, ["prometheus"]).destination
    activity = (
        (root / "scripts/observability-test.sh")
        .read_text()
        .split("# Inspect actual scraped series:", 1)[0]
    )
    # PromQL timestamp() filtering uses scrape time; JSON evaluation time remains 1002.
    for sample_time, expected in ((1001, 0), (999, 1)):
        replay = tmp_path / f"replay-{sample_time}"
        replay.mkdir()
        executable = replay / "activity.sh"
        executable.write_text(
            r"""
docker() {
  case "$*" in *promtool*) return 0 ;; esac
  program=$(cat)
  case "$program" in
    *text_string_to_metric_families*)
      printf '%s\n' '{"before":0.0,"after":7.0,"completed":1000.0}'
      return 0
      ;;
  esac
  for last do :; done
  case "$last" in
    'sum(d0_http_requests_total{route="/api/v1/health"})')
      count=0
      test ! -f "$D0_REPLAY_ROOT/count" || count=$(cat "$D0_REPLAY_ROOT/count")
      printf '%s' "$((count + 1))" >"$D0_REPLAY_ROOT/count"
      if [ "$count" -eq 0 ]; then
        printf '%s\n' '{"result":[{"metric":{},"value":[999.0,"1"]}],"resultType":"vector"}'
      else
        printf '%s\n' '{"result":[{"metric":{},"value":[1001.0,"7"]}],"resultType":"vector"}'
      fi
      ;;
    *'timestamp(d0_http_requests_total'*)
      if [ "$D0_REPLAY_SAMPLE_TIME" -lt 1000 ]; then
        printf '%s\n' '{"result":[],"resultType":"vector"}'
      else
        printf '%s\n' '{"result":[{"metric":{},"value":[1002.0,"7"]}],"resultType":"vector"}'
      fi
      ;;
    -) ;;
    *) return 2 ;;
  esac
}
sleep() { :; }
"""
            + activity
        )
        completed = subprocess.run(  # noqa: S603 - fixed shell replaying a generated script
            ["/bin/sh", str(executable)],
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "D0_OBSERVABILITY_EVIDENCE": str(replay / "evidence"),
                "D0_REPLAY_ROOT": str(replay),
                "D0_REPLAY_SAMPLE_TIME": str(sample_time),
            },
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert completed.returncode == expected, completed.stderr
        if expected:
            assert "known activity was not" in completed.stderr
            assert "scraped yet" in completed.stderr


def test_kubernetes_observability_python_heredocs_forward_stdin(tmp_path: Path) -> None:
    root = generate(tmp_path, ["prometheus"]).destination
    script = (root / "scripts/kubernetes-observability-test.sh").read_text()
    command = 'kubectl -n "$namespace" exec -i "deploy/$release-api" -- python -'
    assert script.count(command) == 2
    assert 'kubectl -n "$namespace" exec "deploy/$release-api" -- python -' not in script
    dashboard_command = (
        '["kubectl", "-n", namespace, "exec", "-i", '
        'f"deploy/{release}-api", "--", "python", "-", release, target["expr"]],'
    )
    assert dashboard_command in script


def test_static_frontend_prometheus_prunes_empty_http_probe_job(tmp_path: Path) -> None:
    root = generate(tmp_path, ["prometheus"]).destination
    configuration = yaml.safe_load((root / "observability/prometheus.yml").read_text())
    jobs = {job["job_name"]: job for job in configuration["scrape_configs"]}
    assert set(jobs) == {"d0-api", "prometheus", "d0-tcp-probes"}
    assert (
        'or absent(up{job="d0-http-probes"})' not in (root / "observability/rules.yml").read_text()
    )
    for script in ("observability-test.sh", "kubernetes-observability-test.sh"):
        operations = (root / "scripts" / script).read_text()
        assert '    "d0-http-probes",\n' not in operations
        assert '    "d0-tcp-probes",\n' in operations

    matomo_root = generate(tmp_path / "matomo", ["prometheus", "matomo"]).destination
    matomo_configuration = yaml.safe_load(
        (matomo_root / "observability/prometheus.yml").read_text()
    )
    matomo_jobs = {job["job_name"]: job for job in matomo_configuration["scrape_configs"]}
    assert matomo_jobs["d0-http-probes"]["static_configs"] == [
        {
            "targets": ["$D0_SERVICE_MATOMO_HOST:8080/d0-health.php"],
            "labels": {"service": "matomo"},
        }
    ]


def test_prometheus_entrypoint_substitutes_real_service_hosts(tmp_path: Path) -> None:
    result = generate(tmp_path, ["prometheus"])
    root = result.destination
    script = (root / "observability/render-prometheus.sh").read_text()
    template = tmp_path / "prometheus.yml.template"
    rendered = tmp_path / "prometheus.yml"
    template.write_text(
        "targets: ['$D0_SERVICE_API_HOST:8000', '$D0_SERVICE_FRONTEND_HOST:8080']\n"
    )
    script = script.replace("/etc/prometheus/prometheus.yml.template", str(template))
    script = script.replace("/tmp/prometheus.yml", str(rendered))  # noqa: S108
    script = script[: script.index("exec /bin/prometheus")] + 'exec cat "$rendered"\n'
    executable = tmp_path / "render-prometheus.sh"
    executable.write_text(script)
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "D0_SERVICE_API_HOST": "api.internal",
        "D0_SERVICE_FRONTEND_HOST": "frontend.internal",
    }
    completed = subprocess.run(  # noqa: S603 - execute a generated test fixture
        ["/bin/sh", str(executable)],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.stdout == "targets: ['api.internal:8000', 'frontend.internal:8080']\n"

    del environment["D0_SERVICE_FRONTEND_HOST"]
    unresolved = subprocess.run(  # noqa: S603 - execute a generated test fixture
        ["/bin/sh", str(executable)],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert unresolved.returncode != 0
    assert "unresolved service host" in unresolved.stderr


def test_matomo_has_dedicated_state_online_operations_and_isolated_restore(
    tmp_path: Path,
) -> None:
    result = generate(tmp_path, ["matomo"])
    root = result.destination
    catalog = yaml.safe_load((root / "deploy/catalog.yaml").read_text())
    for service in ("matomo", "matomo-db"):
        assert catalog["services"][service]["module"] == "matomo"
        assert catalog["services"][service]["exposure"] == "internal"
    assert catalog["services"]["matomo-db"]["singleton"] is True
    assert catalog["services"]["matomo-db"]["scalable"] is False
    assert catalog["volumes"]["matomo-data"]["access_mode"] == "ReadWriteMany"
    for job in ("matomo-archive", "matomo-retention", "matomo-backup"):
        assert job in catalog["operational_jobs"]
    assert catalog["operational_jobs"]["matomo-backup"]["retention"] is True

    local = yaml.safe_load((root / "deploy/overlays/local.yaml").read_text())
    assert local["config"]["MATOMO_RAW_RETENTION_DAYS"] == 180
    assert local["config"]["MATOMO_REPORT_RETENTION_MONTHS"] == 24
    for secret in (
        "matomo-db-admin",
        "matomo-db-runtime",
        "matomo-db-backup",
        "matomo-admin",
        "matomo-restic-repository",
    ):
        assert secret in local["secrets"]
    for schedule in ("matomo-archive", "matomo-retention", "matomo-backup"):
        assert local["schedules"][schedule]["concurrency"] == "Forbid"

    init = (root / "scripts/matomo/init.sh").read_text()
    assert "bootstrap.php" in init
    assert "enable_browser_archiving_triggering" in init
    assert init.index("D0_BACKUP_TAG=d0-matomo-pre-upgrade") < init.index(
        "php /operations/bootstrap.php install"
    )
    assert "matomo-restic-repository" in catalog["jobs"]["matomo-init"]["secret_refs"]
    assert {mount["name"] for mount in catalog["jobs"]["matomo-init"]["volume_mounts"]} == {
        "matomo-data",
        "matomo-backups",
        "matomo-backup-work",
    }
    bootstrap = (root / "scripts/matomo/bootstrap.php").read_text()
    assert "(new Environment('cli'))->init()" in bootstrap
    assert "final class MatomoOperationException extends RuntimeException" in bootstrap
    assert "throw new RuntimeException" not in bootstrap
    assert "get_class($error)" in bootstrap
    assert "$operation = in_array($mode, $knownOperations, true)" in bootstrap
    assert "$error instanceof MatomoOperationException" in bootstrap
    assert bootstrap.count("$error->getMessage()") == 1
    assert "executeDataPurge" not in bootstrap
    assert "StaticContainer::get(LogDataPurger::class)" in bootstrap
    assert "ReportsPurger::make($settings, PrivacyManager::getAllMetricsToKeep())" in bootstrap
    backup = (root / "scripts/matomo/backup.sh").read_text()
    assert "--single-transaction" in backup
    assert "restic backup" in backup
    assert "restic forget" in backup
    assert "restic check" in backup
    assert '--tag "$backup_tag"' in backup
    assert 'restic forget --tag "$backup_tag" --group-by host,tags' in backup
    assert "d0-matomo|d0-matomo-pre-upgrade" in backup
    restore = (root / "scripts/matomo/restore.sh").read_text()
    for suppression in ("D0_RESTORE_ISOLATED", "emails_enabled", "enable_internet_features"):
        assert suppression in restore
    assert "RESTORE_LIVE_SERVER_UUID" in restore
    assert "SELECT @@GLOBAL.server_uuid" in restore
    assert "target is the live MariaDB server" in restore
    assert restore.index("target_uuid=") < restore.index("restic restore")
    archive = (root / "scripts/matomo/archive.sh").read_text()
    assert "flock --nonblock 9" in archive
    assert 'mkdir "$lock"' not in archive
    assert '--url="http://${D0_SERVICE_MATOMO_HOST:-matomo}:8080"' in archive
    assert "MATOMO_ARCHIVE_URL" not in archive
    operations_image = (root / "docker/matomo-operations.Dockerfile").read_text()
    assert "util-linux" in operations_image
    rights = (root / "scripts/matomo/rights.sh").read_text()
    assert "umask 077" in rights
    assert 'rm -f -- "$output"' in rights
    operations = (root / "scripts/matomo/operations-test.sh").read_text()
    assert (
        "$compose --profile operations config --format json | python3 -c "
        '\'import json,sys; print(json.load(sys.stdin)["services"]["matomo-backup"]["image"])\''
    ) in operations
    assert "concurrent" in operations
    assert "rights" in operations
    assert "docker kill" in operations
    assert 'minikube_local cp "$work/bin/$wrapper" "$work/bin/$wrapper"' in operations
    assert operations.count("until operation_file_exists control/archive-started; do") == 2
    assert "until operation_file_exists control/dump-started; do" in operations
    assert "operation_file_remove control/archive-started" in operations
    assert '/usr/local/bin/php "$@" &' in operations
    assert '/usr/bin/php "$@"' not in operations
    assert '[ "$(operation_file_mode rights/export.json)" = 600 ]' in operations
    assert "minikube_local ssh \"sudo stat -c '%a' '$work/$1'\" | tr -d '\\r'" in operations
    assert "! operation_file_exists rights/invalid.json" in operations
    assert "Owned remote Matomo operations temporary-directory cleanup failed" in operations
    assert "live_database_container" in operations
    assert 'docker network create --internal "$restore_network"' in operations
    assert 'RESTORE_NETWORK="${project}_backend"' in operations
    assert "SCHEMA_NAME = 'matomo_restore'" in operations
    assert "pre_upgrade_repository" in operations
    assert operations.count("/var/www/html/d0-operations/core-version") == 3
    assert "/matomo-data/d0-operations/core-version" not in operations
    assert "D0_SECRET_MATOMO_RESTIC_REPOSITORY_FILE=/run/secrets/missing" in operations
    assert "d0-matomo-pre-upgrade" in operations
    for drill in (operations, (root / "scripts/matomo/kubernetes-operations-test.sh").read_text()):
        assert "matomo_archive_numeric_1900_01" in drill
        assert "matomo_archive_blob_1900_01" in drill
        assert "did not purge the expired $archive_type report" in drill
        assert drill.count("matomo-retention") >= 2
        assert "D0_SECRET_MATOMO_RESTIC_REPOSITORY_FILE" in drill
        assert "/run/secrets/missing" in drill
        assert "d0-matomo-pre-upgrade" in drill
        assert "0.0.0-test" in drill
    rewrite = (
        'restic_run "$repository" rewrite "$snapshot" --new-time \'2000-01-01 00:00:00\' --forget'
    )
    assert rewrite in operations
    assert operations.index(rewrite) < operations.index("D0_RETENTION_GENERATIONS=1")
    kubernetes = (root / "scripts/matomo/kubernetes-operations-test.sh").read_text()
    assert kubernetes.count("/var/www/html/d0-operations/core-version") == 3
    assert "/matomo-data/d0-operations/core-version" not in kubernetes
    assert "RESTORE_LIVE_SERVER_UUID" in kubernetes
    assert '"k8s-app": "kube-dns"' in kubernetes


def test_grafana_nested_shell_payload_is_valid(tmp_path: Path) -> None:
    environment = SandboxedEnvironment(
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    for source, command in (
        ("observability-test.sh.j2", "$compose exec -T grafana sh -c '"),
        (
            "kubernetes-observability-test.sh.j2",
            'kubectl -n "$namespace" exec "statefulset/$release-grafana" -- sh -c \'',
        ),
    ):
        template = Release.bundled().templates[("prometheus", f"templates/{source}")]
        for authenticated in (False, True):
            modules = ["core", "prometheus", "grafana"]
            if authenticated:
                modules.append("auth")
            operations = environment.from_string(template).render(modules=modules)
            payload = command + operations.split(command, 1)[1].split("\nprintf ", 1)[0]
            captured = tmp_path / f"{source}-{authenticated}.sh"
            harness = (
                """
capture_nested() {
  while [ "$#" -gt 0 ]; do
    if [ "$1" = "-c" ]; then
      shift
      printf '%s' "$1" >"$D0_CAPTURE"
      return 0
    fi
    shift
  done
  return 1
}
docker() { capture_nested "$@"; }
kubectl() { capture_nested "$@"; }
compose="docker compose -f compose.yaml"
release=telemetry
namespace=telemetry
"""
                + payload
            )
            completed = subprocess.run(
                ["/bin/sh"],
                input=harness,
                text=True,
                env={"D0_CAPTURE": str(captured)},
                check=False,
                capture_output=True,
            )
            assert completed.returncode == 0, completed.stderr
            nested = subprocess.run(  # noqa: S603 - fixed shell checking generated payload
                ["/bin/sh", "-n", str(captured)],
                check=False,
                capture_output=True,
                text=True,
            )
            assert nested.returncode == 0, nested.stderr
            nested_payload = captured.read_text()
            assert "= 401" in nested_payload
            if not authenticated:
                secret = tmp_path / f"grafana-admin-{source}"
                secret.write_text("test-password\n")
                responses = """
wget() {
  case "$*" in
    *--server-response*) printf 'HTTP/1.1 401 Unauthorized\\n' ;;
    */api/user) printf '%s\\n' '{"isGrafanaAdmin":true}' ;;
    */api/datasources/uid/d0-prometheus) printf '%s\\n' '{"type":"prometheus"}' ;;
    */api/dashboards/uid/d0-application) printf '%s\\n' '{"uid":"d0-application"}' ;;
    *) return 2 ;;
  esac
}
"""
                executed = subprocess.run(
                    ["/bin/sh"],
                    input=responses + nested_payload,
                    text=True,
                    env={"D0_SECRET_GRAFANA_ADMIN_FILE": str(secret)},
                    check=False,
                    capture_output=True,
                )
                assert executed.returncode == 0, executed.stderr
            else:
                responses = """
wget() {
  case "$*" in
    *--server-response*) printf 'HTTP/1.1 401 Unauthorized\\n' ;;
    */login) printf '%s\\n' 'Keycloak' ;;
    *) return 2 ;;
  esac
}
grep() { return 0; }
"""
                executed = subprocess.run(
                    ["/bin/sh"],
                    input=responses + nested_payload,
                    text=True,
                    check=False,
                    capture_output=True,
                )
                assert executed.returncode == 0, executed.stderr
            expected = (
                "local authentication is not disabled"
                if authenticated
                else "dashboard provisioning failed"
            )
            assert expected in nested_payload


def test_static_matomo_integrity_allows_only_the_declared_site_id_substitution(
    tmp_path: Path,
) -> None:
    root = generate(tmp_path, ["angular-static", "matomo"]).destination
    verifier = root / "scripts/verify_static_response.py"
    source = root / "source.html"
    served = root / "served.html"
    original = (root / "frontend/src/index.html").read_bytes()
    placeholder = b'<meta name="d0-matomo-site-id" content="unconfigured" />'
    injected = b'<meta name="d0-matomo-site-id" content="7" />'
    assert original.count(placeholder) == 1
    source.write_bytes(original)

    def verify(content: bytes) -> int:
        served.write_bytes(content)
        return subprocess.run(  # noqa: S603 - generated verifier under test
            [sys.executable, str(verifier), str(source), str(served)],
            check=False,
            capture_output=True,
        ).returncode

    assert verify(original.replace(placeholder, injected)) == 0
    for closing in (b"/>", b">"):
        built_placeholder = placeholder[:-3] + closing
        built_injected = injected[:-3] + closing
        built = original.replace(placeholder, built_placeholder)
        source.write_bytes(built)
        assert verify(built.replace(built_placeholder, built_injected)) == 0
        assert verify(built) == 1
        assert verify(built.replace(built_placeholder, injected)) == 1
    source.write_bytes(original)
    for invalid in (
        original,
        original.replace(placeholder, injected) + b"<!-- unexpected change -->",
        original.replace(placeholder, injected + injected),
        original.replace(placeholder, b'<meta name="d0-matomo-site-id" content="0" />'),
        original.replace(placeholder, b'<meta name="d0-matomo-site-id" content="01" />'),
        original.replace(placeholder, b'<meta name="d0-matomo-site-id" content="2147483648" />'),
        original.replace(placeholder, b""),
    ):
        assert verify(invalid) == 1

    source.write_bytes(b"static asset\n")
    assert verify(b"static asset\n") == 0
    assert verify(b"tampered asset\n") == 1
    for script in ("smoke.sh", "kubernetes-test.sh"):
        operations = (root / "scripts" / script).read_text()
        assert "scripts/verify_static_response.py" in operations


def test_matomo_tracking_is_same_origin_and_consent_gated_in_both_renderers(
    tmp_path: Path,
) -> None:
    for rendering in ("angular-static", "angular-ssr"):
        result = generate(tmp_path / rendering, [rendering, "matomo"], rendering)
        root = result.destination
        analytics = (root / "frontend/src/app/analytics.ts").read_text()
        assert "document.createElement('script')" in analytics
        assert "script.src = '/matomo.js'" in analytics
        assert "forgetConsentGiven" in analytics
        assert "deleteCookies" in analytics
        assert "setUserId" not in analytics
        assert "window.location.search" not in analytics
        assert "window.location.hash" not in analytics
        assert "requireConsent" not in analytics
        assert "['setSiteId', '1']" not in analytics
        assert 'meta[name="d0-matomo-site-id"]' in analytics
        assert "__D0_MATOMO_SITE_ID__" not in analytics
        assert (
            '<meta name="d0-matomo-site-id" content="unconfigured" />'
            in (root / "frontend/src/index.html").read_text()
        )
        compose = yaml.safe_load((root / "compose.yaml").read_text())
        assert compose["services"]["frontend"]["environment"]["MATOMO_SITE_ID"] == "1"
        overlay = load_overlay(root / "deploy/overlays/local.yaml", expected="local")
        nondefault = overlay.model_copy(update={"config": {**overlay.config, "MATOMO_SITE_ID": 2}})
        rendered = yaml.safe_load(
            render_compose(load_catalog(root / "deploy/catalog.yaml"), nondefault)
        )
        assert rendered["services"]["frontend"]["environment"]["MATOMO_SITE_ID"] == "2"
        browser = (root / "frontend/tests/browser.spec.ts").read_text()
        assert "path === '/d0-matomo-config.js'" in browser
        assert 'meta[name="d0-matomo-site-id"]' in browser
        for behavior in (
            "zero Matomo requests and cookies before consent",
            "post-opt-in",
            "withdrawal",
        ):
            assert behavior in browser
        nginx = (root / "docker/nginx.conf").read_text()
        assert "location = /matomo.js" in nginx
        assert "location = /matomo.php" in nginx
        assert "location = /d0-matomo-config.js" not in nginx
        assert "env MATOMO_SITE_ID;" in nginx
        assert "js_set $d0_matomo_site_id d0.matomoSiteId;" in nginx
        assert "sub_filter_once on;" in nginx
        assert 'content="$d0_matomo_site_id"' in nginx
        assert "process.env.MATOMO_SITE_ID" in (root / "docker/nginx.js").read_text()
        assert "location /matomo" not in nginx
        assert "script-src 'self'" in nginx
        assert "*" not in nginx.split("Content-Security-Policy", 1)[1].split(";", 1)[0]
        if rendering == "angular-ssr":
            server = (root / "frontend/src/server.ts").read_text()
            assert "script-src 'self'" in server
            assert "matomo" not in server.lower()
