# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from d0.acceptance.lifecycle import (
    ComposeDefinitions,
    ComposeLifecycle,
    InfrastructureError,
    KubernetesLifecycle,
    OwnershipError,
    Resource,
    retry_infrastructure,
)
from d0.acceptance.redaction import Redactor

CONFIGURATION = "cfg-" + "a" * 64


class FakeCompose:
    def __init__(self) -> None:
        self.resources: list[Resource] = []
        self.network_resources: list[Resource] = []
        self.volume_resources: list[Resource] = []
        self.named_only_resources: list[Resource] = []
        self.up_calls = 0
        self.down_calls = 0
        self.failures_before_success = 0
        self.fail_after_create = False
        self.override_services: dict[str, object] = {}
        self.external: tuple[str, ...] = ()

    def containers(self, project: str) -> Sequence[Resource]:
        return list(self.resources)

    def networks(self, project: str) -> Sequence[Resource]:
        return list(self.network_resources)

    def volumes(self, project: str) -> Sequence[Resource]:
        return list(self.volume_resources)

    def named_resources(self, kind: str, names: Sequence[str]) -> Sequence[Resource]:
        resources = (
            self.resources
            if kind == "container"
            else self.network_resources
            if kind == "network"
            else self.volume_resources
        )
        return [
            resource
            for resource in [*resources, *self.named_only_resources]
            if resource.kind == kind and resource.identity in names
        ]

    def definitions(self, project: str, files: Sequence[Path], cwd: Path) -> ComposeDefinitions:
        return ComposeDefinitions(
            services=("web", "worker"),
            networks=("default",),
            volumes=("data",),
            container_names=("one", "two"),
            network_names=("network",),
            volume_names=("volume",),
            external=self.external,
        )

    def up(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> None:
        self.up_calls += 1
        document = json.loads(override.read_text(encoding="utf-8"))
        self.override_services = document["services"]
        if self.failures_before_success:
            self.failures_before_success -= 1
            raise InfrastructureError("temporary daemon failure")
        labels = document["services"]["web"]["labels"]
        self.resources = [
            Resource("one", labels, "container"),
            Resource("two", labels, "container"),
        ]
        self.network_resources = [Resource("network", labels, "network")]
        self.volume_resources = [Resource("volume", labels, "volume")]
        if self.fail_after_create:
            raise InfrastructureError("failed after containers started")

    def down(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> None:
        self.down_calls += 1
        self.resources = []
        self.network_resources = []
        self.volume_resources = []

    def logs(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> str:
        return "service log token=s3cr3t\n"


def compose(backend: FakeCompose, tmp_path: Path, run_id: str = "run-one") -> ComposeLifecycle:
    return ComposeLifecycle(
        backend,
        (tmp_path / "compose.yaml",),
        tmp_path,
        tmp_path / "evidence",
        CONFIGURATION,
        run_id=run_id,
        redactor=Redactor(("s3cr3t",)),
    )


def test_compose_owns_labels_and_cleans_only_its_project(tmp_path: Path) -> None:
    backend = FakeCompose()
    lifecycle = compose(backend, tmp_path)
    lifecycle.start()
    assert backend.up_calls == 1
    assert set(backend.override_services) == {"web", "worker"}
    assert len(backend.resources) == 2
    for resource in backend.resources:
        assert resource.labels["d0.dev/acceptance-owned"] == "true"
        assert resource.labels["d0.dev/acceptance-project"] == lifecycle.project
    lifecycle.cleanup()
    assert backend.down_calls == 1
    assert backend.resources == []


def test_compose_names_are_parallel_safe(tmp_path: Path) -> None:
    first = compose(FakeCompose(), tmp_path, "parallel-one")
    second = compose(FakeCompose(), tmp_path, "parallel-two")
    assert first.project != second.project
    assert first.project.startswith("d0-a-")
    assert second.project.startswith("d0-a-")


def test_compose_refuses_preexisting_project(tmp_path: Path) -> None:
    backend = FakeCompose()
    backend.resources = [Resource("user", {}, "container")]
    with pytest.raises(OwnershipError, match="refusing to adopt"):
        compose(backend, tmp_path).start()
    assert backend.up_calls == 0
    assert backend.down_calls == 0


def test_compose_refuses_preexisting_volume_without_containers(tmp_path: Path) -> None:
    backend = FakeCompose()
    backend.volume_resources = [Resource("user-volume", {}, "volume")]
    with pytest.raises(OwnershipError, match="refusing to adopt"):
        compose(backend, tmp_path).start()
    assert backend.up_calls == 0
    assert backend.down_calls == 0


def test_compose_refuses_unlabeled_resource_with_rendered_name(tmp_path: Path) -> None:
    backend = FakeCompose()
    backend.named_only_resources = [Resource("volume", {}, "volume")]
    with pytest.raises(OwnershipError, match="resource name"):
        compose(backend, tmp_path).start()
    assert backend.up_calls == 0
    assert backend.down_calls == 0


def test_compose_refuses_external_resources(tmp_path: Path) -> None:
    backend = FakeCompose()
    backend.external = ("volume/user-data",)
    with pytest.raises(OwnershipError, match="external Compose resources"):
        compose(backend, tmp_path).start()
    assert backend.up_calls == 0


def test_compose_cleanup_refuses_foreign_container(tmp_path: Path) -> None:
    backend = FakeCompose()
    lifecycle = compose(backend, tmp_path)
    lifecycle.start()
    backend.resources[0] = Resource("user", {}, "container")
    with pytest.raises(OwnershipError, match="refusing user-owned"):
        lifecycle.cleanup()
    assert backend.down_calls == 0


def test_compose_accepts_only_anonymous_volumes_mounted_by_owned_containers(
    tmp_path: Path,
) -> None:
    backend = FakeCompose()
    lifecycle = compose(backend, tmp_path)
    lifecycle.start()
    backend.resources[0] = Resource("one", backend.resources[0].labels, "container", ("anonymous",))
    backend.volume_resources.append(Resource("anonymous", {}, "volume"))
    lifecycle.cleanup()
    assert backend.down_calls == 1


def test_compose_rejects_unattached_anonymous_volume(tmp_path: Path) -> None:
    backend = FakeCompose()
    lifecycle = compose(backend, tmp_path)
    lifecycle.start()
    backend.volume_resources.append(Resource("anonymous", {}, "volume"))
    with pytest.raises(OwnershipError, match="anonymous volume"):
        lifecycle.cleanup()
    assert backend.down_calls == 0


def test_compose_cleanup_refuses_foreign_volume(tmp_path: Path) -> None:
    backend = FakeCompose()
    lifecycle = compose(backend, tmp_path)
    lifecycle.start()
    backend.volume_resources = [Resource("volume", {}, "volume")]
    with pytest.raises(OwnershipError, match="refusing user-owned"):
        lifecycle.cleanup()
    assert backend.down_calls == 0


def test_compose_retries_only_bounded_infrastructure_errors(tmp_path: Path) -> None:
    backend = FakeCompose()
    backend.failures_before_success = 1
    lifecycle = compose(backend, tmp_path)
    lifecycle.start()
    assert backend.up_calls == 2
    lifecycle.cleanup()


def test_partial_compose_failure_preserves_redacted_evidence_then_cleans(
    tmp_path: Path,
) -> None:
    backend = FakeCompose()
    backend.fail_after_create = True
    with pytest.raises(InfrastructureError, match="failed after"):
        compose(backend, tmp_path).start()
    assert backend.up_calls == 2
    assert backend.down_calls == 1
    assert backend.resources == []
    log = (tmp_path / "evidence" / "compose.log").read_text(encoding="utf-8")
    assert "service log" in log
    assert "s3cr3t" not in log


class FakeKubernetes:
    def __init__(self) -> None:
        self.labels: dict[str, str] | None = None
        self.create_calls = 0
        self.delete_calls = 0
        self.failures_before_success = 0
        self.fail_after_create = False
        self.foreign_after_create = False

    def namespace_labels(self, namespace: str) -> Mapping[str, str] | None:
        return self.labels

    def create_namespace(self, namespace: str, labels: Mapping[str, str]) -> None:
        self.create_calls += 1
        if self.failures_before_success:
            self.failures_before_success -= 1
            raise InfrastructureError("temporary API failure")
        self.labels = {} if self.foreign_after_create else dict(labels)
        if self.fail_after_create or self.foreign_after_create:
            raise InfrastructureError("failed after namespace creation")

    def delete_namespace(self, namespace: str) -> None:
        self.delete_calls += 1
        self.labels = None

    def evidence(self, namespace: str) -> Mapping[str, str]:
        return {
            "kubernetes-resources.yaml": "kind: Pod\n",
            "kubernetes-web.log": "password=s3cr3t\n",
        }


def kubernetes(
    backend: FakeKubernetes, tmp_path: Path, run_id: str = "run-one"
) -> KubernetesLifecycle:
    return KubernetesLifecycle(
        backend,
        tmp_path / "evidence",
        CONFIGURATION,
        run_id=run_id,
        redactor=Redactor(("s3cr3t",)),
    )


def test_kubernetes_namespace_is_unique_labelled_and_cleaned(tmp_path: Path) -> None:
    backend = FakeKubernetes()
    lifecycle = kubernetes(backend, tmp_path)
    lifecycle.start()
    assert backend.labels is not None
    assert backend.labels["d0.dev/acceptance-run"] == "run-one"
    lifecycle.cleanup()
    assert backend.delete_calls == 1
    assert backend.labels is None


def test_kubernetes_refuses_existing_namespace_without_mutation(tmp_path: Path) -> None:
    backend = FakeKubernetes()
    backend.labels = {"user-owned": "true"}
    with pytest.raises(OwnershipError, match="refusing to adopt"):
        kubernetes(backend, tmp_path).start()
    assert backend.create_calls == 0
    assert backend.delete_calls == 0


def test_kubernetes_cleanup_refuses_relabelled_namespace(tmp_path: Path) -> None:
    backend = FakeKubernetes()
    lifecycle = kubernetes(backend, tmp_path)
    lifecycle.start()
    backend.labels = {"user-owned": "true"}
    with pytest.raises(OwnershipError, match="refusing user-owned"):
        lifecycle.cleanup()
    assert backend.delete_calls == 0


def test_kubernetes_infrastructure_retry_and_parallel_names(tmp_path: Path) -> None:
    backend = FakeKubernetes()
    backend.failures_before_success = 1
    lifecycle = kubernetes(backend, tmp_path, "parallel-one")
    lifecycle.start()
    assert backend.create_calls == 2
    other = kubernetes(FakeKubernetes(), tmp_path, "parallel-two")
    assert lifecycle.namespace != other.namespace
    lifecycle.cleanup()


def test_partial_kubernetes_failure_preserves_evidence_and_cleans(tmp_path: Path) -> None:
    backend = FakeKubernetes()
    backend.fail_after_create = True
    with pytest.raises(InfrastructureError, match="failed after"):
        kubernetes(backend, tmp_path).start()
    assert backend.create_calls == 2
    assert backend.delete_calls == 1
    log = (tmp_path / "evidence" / "kubernetes-web.log").read_text(encoding="utf-8")
    assert "password=<redacted>" in log
    assert "s3cr3t" not in log


def test_kubernetes_foreign_race_is_not_read_or_deleted(tmp_path: Path) -> None:
    backend = FakeKubernetes()
    backend.foreign_after_create = True
    with pytest.raises(OwnershipError, match="refusing user-owned"):
        kubernetes(backend, tmp_path).start()
    assert backend.delete_calls == 0
    assert not (tmp_path / "evidence" / "kubernetes-web.log").exists()


def test_assertion_errors_are_never_retried() -> None:
    calls = 0

    def assertion() -> None:
        nonlocal calls
        calls += 1
        raise AssertionError("real acceptance failure")

    with pytest.raises(AssertionError, match="real acceptance failure"):
        retry_infrastructure(assertion, attempts=3)
    assert calls == 1


def test_infrastructure_retries_have_a_hard_bound() -> None:
    calls = 0

    def infrastructure() -> None:
        nonlocal calls
        calls += 1
        raise InfrastructureError("still unavailable")

    with pytest.raises(InfrastructureError):
        retry_infrastructure(infrastructure, attempts=3)
    assert calls == 3
    with pytest.raises(ValueError, match="between 1 and 3"):
        retry_infrastructure(infrastructure, attempts=4)
    assert calls == 3
