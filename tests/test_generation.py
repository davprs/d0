# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Public generated-file seam, clean-room determinism, pruning, and rollback."""

from pathlib import Path

import pytest
from conftest import tracked_tree, update_yaml, write_profile

from d0.catalog import Release
from d0.errors import GenerationError, ReleaseError
from d0.generator import generate_project, write_atomic
from d0.merge import MergeInput, merge_documents


def test_clean_room_double_generation_is_byte_identical(tmp_path: Path) -> None:
    first_room = tmp_path / "clean-one"
    second_room = tmp_path / "clean-two"
    first_room.mkdir()
    second_room.mkdir()
    modules = ["api", "angular-static", "postgres", "redis"]
    first_profile = write_profile(first_room / "d0.yaml", modules)
    second_profile = write_profile(second_room / "d0.yaml", list(reversed(modules)))

    first = generate_project(first_profile, first_room / "output")
    second = generate_project(second_profile, second_room / "output")

    assert tracked_tree(first.destination) == tracked_tree(second.destination)
    assert first.files == second.files
    assert first.profile.modules == [
        "angular",
        "angular-static",
        "api",
        "core",
        "postgres",
        "redis",
        "ui-spartan",
    ]
    assert (first.destination / "d0.normalized.yaml").read_text(
        encoding="utf-8"
    ) == first.profile.to_yaml()
    assert not list(first.destination.rglob("*.pyc"))
    assert not list(first.destination.rglob("__pycache__"))

    for path in first.destination.rglob("*.py"):
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
    assert (first.destination / "frontend/package-lock.json").is_file()
    angular = (first.destination / "frontend/angular.json").read_text(encoding="utf-8")
    assert '"inlineCritical": false' in angular
    assert (first.destination / "db/versions/0001_notes.py").is_file()
    assert (first.destination / "compose.yaml").is_file()
    assert (first.destination / "chart/templates/resources.yaml").is_file()
    assert not (first.destination / "helm").exists()


def test_database_jobs_depend_on_postgresql_and_network_policy_selects_them(
    tmp_path: Path,
) -> None:
    import yaml

    result = generate_project(write_profile(tmp_path / "d0.yaml", []), tmp_path / "minimal")
    catalog = yaml.safe_load((result.destination / "deploy/catalog.yaml").read_text())
    assert catalog["jobs"]["postgres-migrate"]["dependencies"]["services"] == ["postgres"]
    assert catalog["operational_jobs"]["postgres-backup"]["dependencies"]["services"] == [
        "postgres"
    ]

    chart = list(
        yaml.safe_load_all((result.destination / "chart/templates/resources.yaml").read_text())
    )
    postgres_policy = next(
        document
        for document in chart
        if document["kind"] == "NetworkPolicy"
        and document["metadata"]["labels"].get("d0.dev/service") == "postgres"
    )
    selectors = [
        source["podSelector"]["matchLabels"]
        for rule in postgres_policy["spec"]["ingress"]
        for source in rule.get("from", [])
        if "podSelector" in source
    ]
    assert {"d0.dev/job": "postgres-migrate"} in selectors
    assert {"d0.dev/operational-job": "postgres-backup"} in selectors


def test_frontend_owns_tls_redirect_cidr_and_browser_security_headers(tmp_path: Path) -> None:
    result = generate_project(write_profile(tmp_path / "d0.yaml", []), tmp_path / "minimal")
    nginx = (result.destination / "docker/nginx.conf").read_text()
    assert "listen 8080 $D0_TLS_LISTEN;" in nginx
    assert "$D0_TLS_CERTIFICATE_DIRECTIVES" in nginx
    assert "$D0_EXPOSURE_ALLOW_RULES" in nginx
    assert "$D0_REAL_IP_DIRECTIVES" in nginx
    assert "deny all;" in nginx
    assert "map $http_host $d0_public_origin" in nginx
    assert nginx.count('if ($d0_public_origin = "") { return 421; }') == 2
    assert "return 308 $d0_public_origin$request_uri;" in nginx
    assert "map_hash_bucket_size 256;" in nginx
    assert "$host$D0_REDIRECT" not in nginx
    assert nginx.count("add_header Content-Security-Policy") == 1
    browser = (result.destination / "frontend/tests/browser.spec.ts").read_text()
    assert "CSP prevents inline script injection" in browser
    assert "CSP rejects eval and Function in an allowed external script" in browser
    assert "page.addScriptTag({ url: '/__d0_csp_probe.js' })" in browser
    assert browser.count("EvalError") == 2
    application = (result.destination / "src/app/application.py").read_text()
    assert 'response.headers["X-Content-Type-Options"]' not in application
    makefile = (result.destination / "Makefile").read_text()
    assert 'DATABASE_URL="postgresql+psycopg://app_runtime:$$runtime@' not in makefile
    assert 'REDIS_URL="redis://:$$cache@' not in makefile


def test_generated_stateful_drills_use_private_databases_and_repositories(tmp_path: Path) -> None:
    result = generate_project(write_profile(tmp_path / "d0.yaml", []), tmp_path / "minimal")
    api_tests = (result.destination / "tests/test_api.py").read_text()
    assert "DELETE FROM app.notes" not in api_tests
    assert 'database_name = f"d0_test_{uuid4().hex}"' in api_tests
    assert "SELECT pg_terminate_backend(pid)" in api_tests
    assert 'DROP DATABASE IF EXISTS "{database_name}"' in api_tests
    assert '["CREATE DATABASE", "GRANT CONNECT", "ALEMBIC", "YIELD"]' in api_tests
    assert "finally:\n            admin.dispose()" in api_tests
    assert 'finally:\n        app.extensions["database_engine"].dispose()' in api_tests
    operations = (result.destination / "scripts/operations-test.sh").read_text()
    assert "temporary_root=${D0_ACCEPTANCE_TMPDIR:-$PWD/.runtime}" in operations
    smoke = (result.destination / "scripts/smoke.sh").read_text()
    assert "temporary_root=${D0_ACCEPTANCE_TMPDIR:-$PWD/.runtime}" in smoke
    assert "D0_BACKUP_DATABASE" in operations
    assert 'restore_name="d0-operations-restore-${run_id}"' in operations
    assert "repository=/repository/d0-operations-" in operations
    assert 'D0_BACKUP_DATABASE="$database"' in operations
    assert "live_before=$(live_fingerprint)" in operations
    backup = (result.destination / "scripts/postgres/backup.sh").read_text()
    assert 'database="${D0_BACKUP_DATABASE:-app}"' in backup
    assert '-d "$database"' in backup
    compose = (result.destination / "scripts/compose-test.sh").read_text()
    assert "make backup\nmake operations-test" in compose
    assert "sudo chmod 700 '$project' '$project/.runtime'" in compose
    assert "sudo rm -rf -- '$work'" in compose
    assert 'overlay["exposures"]["frontend"]["host"] = sys.argv[3]' in compose


def test_generated_kubernetes_lifecycle_covers_real_workloads_and_safe_cleanup(
    tmp_path: Path,
) -> None:
    result = generate_project(write_profile(tmp_path / "d0.yaml", []), tmp_path / "minimal")
    script = (result.destination / "scripts/kubernetes-test.sh").read_text()
    for expected in (
        "helm upgrade --install",
        "postgres-kubernetes-test",
        "frontend-kubernetes-test",
        "D0_SECRET_APP_RUNTIME_FILE",
        "api/v1/openapi.json",
        "application/problem+json",
        "static.sha256",
        "D0_KUBE_ACCEPTANCE_RUN",
        "kubectl delete namespace",
        "image build --build-opt target=runtime -t sample-api:local",
        'kubectl -n "$namespace" get pods -o name | while IFS= read -r pod',
        'kubectl -n "$namespace" create -f "$work/postgres-test.yaml"',
        'kubectl -n "$namespace" create -f "$work/postgres-denied-test.yaml"',
        'kubectl -n "$namespace" create -f "$work/frontend-test.yaml"',
        '"postgres-kubernetes-test-", "postgres-network-denied-"',
        "create secret tls local-frontend-tls",
        '"certificate_secret": "local-frontend-tls"',
        'get ingress "${release}-frontend"',
        'base="https://127.0.0.1:$port"',
        'curl --cacert "$work/tls/tls.crt"',
        "Host: attacker.test",
        "Location: https://second.test:$port/redirect-check",
        'D0_PLAYWRIGHT_INSECURE, value: "1"',
        "kubectl get ippools.crd.projectcalico.org -o json",
        "control_plane_port=$(kubectl get endpoints kubernetes",
        '"control_plane_port": int(sys.argv[6])',
        "name: frontend-kubernetes-test-$run_id\n  labels:\n    d0.dev/service: api",
        "unlabeled pod reached PostgreSQL despite NetworkPolicy",
    ):
        assert expected in script
    database_test = (result.destination / "scripts/postgres/kubernetes_db_test.py").read_text()
    assert "definitely-wrong" in database_test
    assert "runtime_ddl_denied" in database_test
    dockerfile = (result.destination / "docker/frontend.Dockerfile").read_text()
    assert "AS browser-test" in dockerfile
    api_dockerfile = (result.destination / "docker/api.Dockerfile").read_text()
    assert " alembic==" in api_dockerfile
    assert "\nCOPY tests ./tests\n" in api_dockerfile
    assert "COPY scripts/operations-test.sh ./scripts/operations-test.sh" in api_dockerfile
    makefile = (result.destination / "Makefile").read_text()
    assert "kube-test:" in makefile
    assert "--network $(BACKEND_NETWORK)" in makefile
    assert '["networks"].values()' in makefile
    assert 'network["name"]' in makefile
    assert "--network minimal_backend" not in makefile


def test_empty_profile_is_dependency_closed_and_prunes_retired_modules(tmp_path: Path) -> None:
    result = generate_project(write_profile(tmp_path / "d0.yaml", []), tmp_path / "minimal")
    root = result.destination

    assert result.profile.modules == [
        "angular",
        "angular-static",
        "api",
        "core",
        "postgres",
        "redis",
        "ui-spartan",
    ]
    for retained in (
        "src/app/application.py",
        "frontend/package.json",
        "db/alembic.ini",
        "compose.yaml",
        "chart/Chart.yaml",
        "deploy/catalog.yaml",
        "deploy/overlays/production.example.yaml",
        "pyproject.toml",
    ):
        assert (root / retained).is_file()
    module_config = (root / "config/modules.yaml").read_text(encoding="utf-8")
    for absent in ("celery", "keycloak", "sqlite", "cache-memory", "cache-redis", "worker"):
        assert absent not in module_config


@pytest.mark.parametrize("modules", [[], ["api"], ["postgres"], ["angular-static"], ["redis"]])
def test_every_supported_partial_selection_normalizes_to_the_complete_application(
    tmp_path: Path, modules: list[str]
) -> None:
    result = generate_project(write_profile(tmp_path / "d0.yaml", modules), tmp_path / "minimal")
    root = result.destination
    assert result.profile.modules == [
        "angular",
        "angular-static",
        "api",
        "core",
        "postgres",
        "redis",
        "ui-spartan",
    ]
    for retained in (
        "src/app/application.py",
        "frontend/package.json",
        "db/alembic.ini",
        "chart/templates/resources.yaml",
    ):
        assert (root / retained).is_file()
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "flask==3.1.3" in pyproject
    assert "sqlalchemy==2.1.9" in pyproject
    assert "redis==" in pyproject


@pytest.mark.parametrize(
    "target", ["compose.yaml", "chart/templates/handwritten.yaml", "helm/app.yaml"]
)
def test_pack_owned_target_topology_is_rejected_before_output(
    tmp_path: Path, bundled_release_copy: Path, target: str
) -> None:
    pack_path = bundled_release_copy / "packs/api/pack.yaml"

    def add_handwritten_topology(data: object) -> None:
        assert isinstance(data, dict)
        data["merges"].append({"target": target, "kind": "text", "value": "not engine-rendered\n"})

    update_yaml(pack_path, add_handwritten_topology)
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="must not hand-write deployment artifacts"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", []),
            destination,
            release=Release.from_path(bundled_release_copy),
        )
    assert not destination.exists()


def test_merger_conflict_fails_before_creating_destination(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    pack_path = bundled_release_copy / "packs/api/pack.yaml"

    def add_conflict(data: object) -> None:
        assert isinstance(data, dict)
        data["merges"].append(
            {
                "target": "config/modules.yaml",
                "kind": "yaml",
                "value": {"modules": {"core": {"owner": "api"}}},
            }
        )

    update_yaml(pack_path, add_conflict)
    release = Release.from_path(bundled_release_copy)
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="Merge conflict.*modules.core.owner.*api.*core"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", ["api", "postgres"]),
            destination,
            release=release,
        )
    assert not destination.exists()
    assert not list(tmp_path.glob(".output.d0-tmp-*"))


def test_merge_conflict_preserves_preexisting_empty_destination(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    pack_path = bundled_release_copy / "packs/api/pack.yaml"

    def add_conflict(data: object) -> None:
        assert isinstance(data, dict)
        data["merges"].append({"target": "NOTICE", "kind": "text", "value": {"not": "text"}})

    update_yaml(pack_path, add_conflict)
    destination = tmp_path / "output"
    destination.mkdir()
    with pytest.raises(GenerationError, match="Text merger.*requires a string"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", ["api", "postgres"]),
            destination,
            release=Release.from_path(bundled_release_copy),
        )
    assert destination.is_dir()
    assert list(destination.iterdir()) == []


def test_strict_template_failure_rolls_back_before_output(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    template = bundled_release_copy / "packs/core/templates/README.md.j2"
    template.write_text("{{ project.undeclared }}\n", encoding="utf-8")
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="README.md.j2.*UndefinedError"):
        generate_project(
            write_profile(tmp_path / "d0.yaml", []),
            destination,
            release=Release.from_path(bundled_release_copy),
        )
    assert not destination.exists()
    assert not list(tmp_path.glob(".output.d0-tmp-*"))


def test_injected_write_failure_rolls_back_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_write_bytes = Path.write_bytes

    def fail_once(path: Path, data: bytes) -> int:
        if ".d0-tmp-" in str(path) and path.name == "README.md":
            raise OSError(5, "injected write failure")
        return original_write_bytes(path, data)

    monkeypatch.setattr(Path, "write_bytes", fail_once)
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="before destination.*committed"):
        generate_project(write_profile(tmp_path / "d0.yaml", []), destination)
    assert not destination.exists()
    assert not list(tmp_path.glob(".output.d0-tmp-*"))


def test_nonempty_destination_is_never_modified(tmp_path: Path) -> None:
    destination = tmp_path / "output"
    destination.mkdir()
    retained = destination / "keep.txt"
    retained.write_text("unchanged\n", encoding="utf-8")
    with pytest.raises(GenerationError, match="must be empty"):
        generate_project(write_profile(tmp_path / "d0.yaml", []), destination)
    assert retained.read_text(encoding="utf-8") == "unchanged\n"
    assert list(destination.iterdir()) == [retained]


def test_write_atomic_refuses_missing_parent(tmp_path: Path) -> None:
    with pytest.raises(GenerationError, match="parent.*must already exist"):
        write_atomic({"file.txt": "content\n"}, tmp_path / "missing/output")


@pytest.mark.parametrize(
    "relative",
    ["../outside", "/absolute", "a/./b", "a//b", "a/", "C:/outside", "C:outside", "bad\x00path"],
)
def test_write_atomic_rejects_unsafe_public_paths(tmp_path: Path, relative: str) -> None:
    destination = tmp_path / "output"
    with pytest.raises(GenerationError, match="Invalid output path"):
        write_atomic({relative: "must not escape\n"}, destination)
    assert not destination.exists()
    assert not (tmp_path / "outside").exists()
    assert not (tmp_path / "a").exists()


def test_structured_mergers_reject_sequence_and_type_conflicts() -> None:
    with pytest.raises(GenerationError, match="items.*first.*second"):
        merge_documents(
            [
                MergeInput("first", "data.json", "json", {"items": [1, 2]}),
                MergeInput("second", "data.json", "json", {"items": [2, 1]}),
            ]
        )
    with pytest.raises(GenerationError, match="enabled"):
        merge_documents(
            [
                MergeInput("first", "data.yaml", "yaml", {"enabled": True}),
                MergeInput("second", "data.yaml", "yaml", {"enabled": 1}),
            ]
        )


def test_structured_mergers_reject_nested_non_string_keys() -> None:
    with pytest.raises(GenerationError, match="mapping with string keys"):
        merge_documents([MergeInput("fixture", "data.yaml", "yaml", {"nested": {1: "invalid"}})])


def test_missing_pack_template_fails_release_loading(
    tmp_path: Path, bundled_release_copy: Path
) -> None:
    (bundled_release_copy / "packs/api/templates/application.py.j2").unlink()
    with pytest.raises(ReleaseError, match="api.*template.*cannot be read"):
        Release.from_path(bundled_release_copy)
    assert not (tmp_path / "output").exists()
