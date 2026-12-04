<!-- SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Deployment engine

`d0.deployment` is the small integration surface for feature-module deployment contributions. It renders one declarative catalog to both Docker Compose and one module-conditional Helm chart. It does **not** implement application, authentication, storage, telemetry, or analytics modules; the representative entries under `tests/fixtures/deployment/` exist only to test the engine.

## Module contributions and overlays

A `DeploymentCatalog` owns these entries independently of target YAML:

- `services`: module, stateless/stateful kind, dependencies, startup/readiness/liveness probes, ports and exposure, networks, volume mounts, singleton/scaling/rollout behavior, configuration and external-secret references;
- `volumes` and `networks`: module and owner, retention, purpose, internal isolation, and per-internal-network `control_plane_access` permission for dependency waiters;
- `jobs`: idempotent initialization dependencies, bounded attempts/backoff/deadline, and references;
- `operational_jobs`: independently scheduled work, dependencies, retention contribution, and references.

Merge module contributions with `DeploymentCatalog.merge(...)`. Conflicting entries and unknown owners/dependencies fail validation. `catalog.select(modules)` removes unselected entries and dependency edges to them. `core` is always active. Both renderers consume the same selected view:

```python
from d0.deployment import LocalOverlay, render_compose, render_helm

compose_yaml = render_compose(catalog, LocalOverlay.model_validate(overlay_data))
chart = render_helm(catalog, production_overlay)
chart.write(output_directory / "chart")
```

`LocalOverlay` and `ProductionOverlay` are strict Pydantic models with `extra="forbid"`. YAML loading uses `load_overlay(path, expected="local" | "production")`; expecting production therefore rejects a local overlay before rendering. `load_catalog(path)` applies the same strict catalog parsing.

Overlays own image references, replicas, CPU/memory requests and limits, volume sizes, nonsecret configuration, external secret references, origins/TLS, exposure, proxy and CIDR policy, control-plane host CIDRs, UTC schedules, retention, and rollout revision. Every active service/Job image and the dependency-wait image are required for local as well as production rendering. Public origins accept only HTTP(S) URLs with a syntactically valid IP or DNS host (Unicode DNS names are IDNA-normalized), an optional valid port, and no credentials, non-root path, query, or fragment; whitespace, malformed IP/DNS values, wildcards, and port zero are rejected. When public exposure renders an Ingress, DNS origins retain their validated `rules.host` values, while IP-based origins deliberately render hostless rules because Kubernetes forbids IP literals there; a hostless TLS entry supplies the default certificate for those IP-based rules. Feature selection is not duplicated in service-specific renderer conditionals. Active dependency cycles, including self-dependencies, are source-validation failures rather than renderer exceptions.

Production requires all of the following:

- every active image and the dependency-wait image pinned by `@sha256:<64 hex>`;
- explicit finite requests/limits for every active service and Job, retained-PVC sizes, UTC schedules with deadlines/timeouts, and bounded retention with pruning and integrity checks;
- enabled verified HTTPS/TLS with a non-placeholder external Kubernetes TLS Secret and explicit non-loopback public origins;
- external non-default Secret references only—there is no field for inline secret values;
- no source mounts, debug behavior, floating tags, management publication, internal-service exposure, wildcard trusted proxies, or inconsistent trusted-proxy CIDR/count settings;
- exactly one replica for singleton and stateful services.

CIDRs use Python's IP-address semantics. Bare IPv4 and IPv6 addresses normalize to `/32` and `/128`; host bits in a network normalize to the network address. `control_plane_cidrs` accepts only unique host-only `/32` or `/128` destinations and defaults to `10.96.0.1/32`; set it to the actual `kubernetes.default` Service ClusterIP(s), or to reachable API endpoints where that virtual Service IP is not used. Internal networks enable this destination separately with `control_plane_access: true`, and only waiter-bearing Pods receive the rule. Every internal-only workload with service/Job dependencies must attach to at least one network explicitly enabling that access, and the overlay must provide at least one host CIDR; source validation fails otherwise because its `kubectl wait` init containers could not reach the API. Non-waiter workloads on the same network never receive the API egress rule. Management exposure on a non-loopback Compose host requires a nonempty, non-universe allowlist. Enabled management exposure renders `D0_EXPOSURE_ALLOWLIST` into both targets; an empty loopback allowlist defaults to that loopback host's `/32` or `/128`, never to an unrestricted source range. Public and management workloads also receive matching `D0_TRUSTED_PROXIES` and `D0_TRUSTED_PROXY_COUNT` values, whose consistency is validated. For the generated Nginx frontend, only those explicit controller/node CIDRs enable `set_real_ip_from`, `real_ip_header X-Forwarded-For`, and recursive resolution in the public server; direct Compose requests and sources outside those CIDRs never have forwarded headers trusted. Public Helm exposure also uses exactly those controller/node CIDRs as its external NetworkPolicy `ipBlock` sources, because those are the peers seen by the backend; the original-client `exposure.allowlist` is never substituted for them. Production public exposure therefore requires at least one trusted controller/node CIDR. Configure the NGINX Ingress controller consistently with `use-forwarded-headers: "true"` and `proxy-real-ip-cidr` set to the same trusted controller/node CIDRs, so the controller—not arbitrary direct clients—originates the forwarded client chain. Do not use `0.0.0.0/0` or `::/0` as a shortcut. Production management interfaces stay internal and are reached by explicit administrative access such as `kubectl port-forward`.

## Rendered semantics

Compose emits named, namespace-prefixed retained volumes, anonymous non-retained mounts, isolated networks, external Docker secrets, hardening, resource controls, health checks, and only intended host publications. Service dependencies use `service_healthy`. Initialization dependencies use `service_completed_successfully`; initialization has bounded `on-failure` retries and runtime attempt/backoff/deadline values. Operational Jobs are one-shot services in the `operations` profile and are invoked by an external scheduler, never by an application scheduler.

Compose external secrets use key-specific long-syntax mounts: alias `api-database` with key `credentials` is mounted at `/run/secrets/api-database/credentials`, and `D0_SECRET_API_DATABASE_FILE` identifies that path. The external Docker secret named by the reference must therefore contain that **single key's value**, not a JSON bundle or an entire Kubernetes Secret. The key is part of the audited artifact semantics and is never ignored.

For enabled public TLS exposure, `tls.certificate_secret` names an external `kubernetes.io/tls` Secret containing **both** standard keys, `tls.crt` and `tls.key`. Helm mounts those two keys from that same Secret into backend Pods at `/run/d0-tls/tls.crt` and `/run/d0-tls/tls.key`, and uses the same reference for every Ingress TLS entry. Compose's file/blob model remains explicit: the same reference names the certificate Docker secret, while `<certificate-secret>-tls-key` names its companion private-key Docker secret; local `certificate_file` and `private_key_file` pairs can supply those two mounts without storing values in the overlay. Public entrypoint images must honor the audited `D0_TLS_*`, `D0_ORIGIN_HOST_MAP`, and `D0_EXPOSURE_ALLOWLIST` environment contract. The generated Nginx frontend accepts only exact configured origin host/port combinations, returns `421` for unknown Host values, and redirects only to the fixed configured origin selected by its map—never to `$host` or another request-derived authority. Docker's published-port syntax alone cannot enforce a source CIDR allowlist, so the engine does not pretend otherwise: compatible entrypoint behavior is required and the exact policy inputs are represented and tamper-audited. Helm renders the original-client allowlist in the NGINX source-range annotation and, separately, the trusted controller/node CIDRs in NetworkPolicy `ipBlock` rules.

Docker has one native health check. Compose uses it for readiness and applies the catalog startup grace as `start_period`. It also emits the complete startup/readiness/liveness commands and timing controls as `D0_<ROLE>_PROBE_*` variables. Compose-compatible service images must run their startup and liveness supervisors from that contract; the variables are not claimed to be Docker-native probes. Helm renders native startup, readiness, and liveness probes. Artifact validation and semantic parity compare all three roles, so deleting or changing startup/liveness semantics fails instead of passing as an ignored target limitation.

The Helm chart contains static templates for the selected modules, so ordinary `helm template`, `upgrade --install`, and `uninstall` work without a custom plugin. It emits:

- Deployments or singleton StatefulSets, Services only for actual listeners, startup/readiness/liveness probes, and explicit resource/security contexts;
- `Recreate` for singleton stateless Deployments, ordered stateful rollout, retained namespace-scoped PVCs annotated `helm.sh/resource-policy: keep`, and bounded writable `emptyDir` temporary storage;
- revisioned initialization Jobs with bounded retries/deadlines, least-privilege RBAC, and explicitly namespaced dependency-wait init containers that wait for ready Pods or completed Jobs;
- NetworkPolicies for every active service, initialization Job, and operational Job/CronJob. Policies select exactly their own Pods and admit only declared workloads sharing at least one catalog network, plus explicit trusted controller/node CIDRs for enabled public exposure. Original-client CIDRs remain enforced by Ingress and Nginx after forwarded-header processing rather than being misidentified as backend peers. Workloads attached only to internal networks also receive `Egress` isolation: only same-network Pod destinations, UDP/TCP 53 to CoreDNS (`k8s-app=kube-dns` in `kube-system`), and—when dependencies actually render waiters on a network with `control_plane_access`—the configured control-plane TCP port (default `443`) to the configured host-only control-plane CIDRs. The first CIDR and `control_plane_port` also set the waiter's direct Kubernetes API endpoint; configure the node/apiserver endpoint and its actual port (for example `6443`) when the CNI evaluates NetworkPolicy after Service DNAT. NetworkPolicy is Pod-scoped, so that API permission applies to the whole waiter-bearing Pod, not just its init containers. Workloads attached to any non-internal network remain ingress-only and retain Compose-equivalent external egress. Compose `internal: true` isolation is unchanged, including its embedded DNS behavior; Helm requires a NetworkPolicy-enforcing CNI. Semantic parity derives application destinations, DNS, and external access from the actual Compose declarations and Helm policy rules; the platform-specific waiter API rule is rendered and exactly audited but is not misrepresented as a Compose application destination. Ingress appears only for enabled public exposure with every configured DNS host and the same external Kubernetes TLS Secret used by backend mounts, and external `secretKeyRef` values are used rather than rendered Secrets;
- CronJobs with UTC schedules, `concurrencyPolicy: Forbid`, `startingDeadlineSeconds`, finite active deadlines, and bounded history. A missed deadline is visible; the engine does not invent catch-up behavior.

Config and secret-reference digests are attached to Compose services and Kubernetes Pod templates. Kubernetes Pods also carry a deterministic `d0.dev/pod-config-digest` fingerprint of their complete nonsecret rendered contract, including direct environment configuration, proxy/exposure settings, external Secret names/keys, references, and rollout identity; Secret values are neither required nor hashed from the external system. Initialization Job names hash the complete immutable Job and Pod template—including image and utility-image digests, resources, security, dependencies, configuration, and secret references—so Helm upgrades replace Jobs when any immutable input changes. `validate_compose_artifact` parses the **actual output** and exactly compares the complete document with the single Compose renderer. `validate_helm_artifact` independently inventories resources by apiVersion/kind/namespace/name and exactly compares each object with the single Helm renderer, regardless of labels. Consequently every unlisted field, inline Compose config, host PID setting, volume driver/bind option, unexpected or duplicate resource, and RBAC wildcard/subject/roleRef change fails closed. Differences report safe paths and reasons without echoing actual values or inline content. `semantic_parity` additionally compares normalized topology, dependencies, all health roles, configuration, secret names/keys, declared networks, allowed ingress sources, application/DNS/external egress, proxy/management policy, exposure, persistence, hardening, resources, retention, and schedules. `setup_rendered` runs all three audits before atomically writing changed files.

## Setup and lifecycle

The repository's `make setup` remains an idempotent `uv sync --frozen`; it never creates or rewrites an Environment Overlay. Deployment targets use explicit user-owned files:

```sh
make deploy-setup \
  DEPLOYMENT_CATALOG=deploy/catalog.yaml \
  DEPLOYMENT_OVERLAY=deploy/local.yaml

make compose-up DEPLOYMENT_CATALOG=deploy/catalog.yaml DEPLOYMENT_OVERLAY=deploy/local.yaml
make compose-down DEPLOYMENT_CATALOG=deploy/catalog.yaml DEPLOYMENT_OVERLAY=deploy/local.yaml
make helm-up DEPLOYMENT_CATALOG=deploy/catalog.yaml DEPLOYMENT_OVERLAY=deploy/production.yaml
make helm-down DEPLOYMENT_CATALOG=deploy/catalog.yaml DEPLOYMENT_OVERLAY=deploy/production.yaml
```

`compose-up`, `helm-up`, and rollout first render and audit current artifacts. Compose uses the overlay namespace as its project name; Helm uses explicit namespaces. Compose `down` never passes volume-deletion flags. Helm uninstall leaves annotated retained PVCs. Neither setup nor lifecycle commands rewrite the source overlay.

The generated acceptance drills use unique run-owned resources instead. Their cleanup attempts every owned removal even after a failure, verifies exact container/network/volume/namespace/database/repository/port-forward/temporary-project absence, and fails the drill for any cleanup or verification error. An earlier functional-test failure retains its original exit status and diagnostics; already-absent resources are the only idempotent exception. Unrelated or relabeled resources are never deleted to make cleanup succeed.

For a controlled configuration change, edit nonsecret configuration or an external Secret **reference**, or increment `rollout_revision` after rotating the value in the external secret system. Then render and explicitly recreate/restart only the intended long-running services:

```sh
make deploy-rollout DEPLOYMENT_TARGET=compose DEPLOYMENT_SERVICE=api \
  DEPLOYMENT_CATALOG=deploy/catalog.yaml DEPLOYMENT_OVERLAY=deploy/production.yaml
make deploy-rollout DEPLOYMENT_TARGET=helm DEPLOYMENT_SERVICE=api \
  DEPLOYMENT_CATALOG=deploy/catalog.yaml DEPLOYMENT_OVERLAY=deploy/production.yaml
```

The revision is a nonsecret rollout token, not a generated secret. Docker Compose uses `--force-recreate --no-deps` for selected services; Helm uses `kubectl rollout restart` for the corresponding Deployment/StatefulSet. Normal `up` also observes changed digests and references.

## Independent host scheduling

Setup renders `operations.cron` and one `operations-<job>.service` / `.timer` pair per operational Job. These are fragments for administrator review; setup never installs into `/etc` or modifies an existing crontab. Generated scheduler files carry an explicit d0 ownership marker. When a Job or host scheduling is removed, setup deletes only stale marked files in the render output's top level; look-alike user files, symlinks, and unmarked files are left untouched. Cron lists, ranges, and steps are converted to systemd lists/ranges/steps, including two `OnCalendar` lines when required to preserve cron's day-of-month/day-of-week OR behavior.

- Cron uses UTC, `flock --nonblock --conflict-exit-code 99`, and `timeout`. Standard cron does not replay runs missed while the host was off; monitor scheduler and last-success age.
- systemd uses `Persistent=false`, the same distinct overlap exit code, and `TimeoutStartSec`. A Job's ordinary exit 1 remains a failure; only overlap exit 99 is a successful skip.
- Cron and systemd invoke `docker compose run --rm <job>` independently of Celery Beat or any application scheduler.

To use systemd, review the generated files, install them as the appropriate system/user units, run `systemctl daemon-reload`, and enable the specific timer. Keep notifications/alerting external and nonsecret. To use cron, merge the reviewed fragment into the intended user's crontab without replacing unrelated entries.

## Production evidence

```sh
make check-prod \
  DEPLOYMENT_CATALOG=deploy/catalog.yaml \
  PRODUCTION_OVERLAY=deploy/production.yaml

# Adds read-only structured `helm status` and `kubectl get` evidence:
make check-prod LIVE=1 \
  DEPLOYMENT_CATALOG=deploy/catalog.yaml \
  PRODUCTION_OVERLAY=deploy/production.yaml
```

The default report is the ignored `artifacts/acceptance/production.txt`. Every check is `PASS`, `FAIL`, or `NOT_RUN`. Offline source/Compose/Helm/parity checks always run; live evidence is `NOT_RUN` unless `LIVE=1`. Offline success therefore reports `NOT_RUN overall` but exits successfully when nothing failed. Any failed source, artifact, parity, or requested live check exits nonzero. There is no permanent-waiver input.

**An exit code of 0 is not production or release certification.** It means only that no executed check failed. Exact release-acceptance aggregation must require `PASS overall` (equivalently, every required check is `PASS`) and must reject any required `NOT_RUN`; in particular, the normal offline report is evidence for offline checks only and cannot satisfy a required live-cluster gate. Automation must inspect the report status, not treat the offline command's zero exit as a release approval.

Reports contain safe field paths and status details, not YAML input snippets, raw command output, inline secret values, or external secret contents. Live mode executes only `helm status RELEASE --namespace NAMESPACE --output=json` and `kubectl get deployments,statefulsets,jobs,cronjobs,pods --namespace NAMESPACE --output=json`. It parses rather than discards that nonsecret structured output: release name/namespace/deployed status must match; workload inventory must be current without missing, duplicate, or obsolete resources; workload and current-Pod init/main images, environment/Secret references, configuration fingerprints, and the complete renderer-owned Pod spec must match the render, including Pod/container security contexts, resources, probes, mounts/volumes, service accounts, commands, and scheduling controls; only exact Kubernetes defaults, current-Pod scheduling/default tolerations, generated service-account admission artifacts, and StatefulSet-owned `hostname` equal to the current Pod name plus `subdomain` equal to that StatefulSet's governing headless `serviceName` are normalized, never arbitrary live-only fields or Deployment Pod hostname overrides; rollout replicas/generations and initialization completion must be healthy; and current d0 Pods must have complete successful/ready container status. Successful current Jobs may retain bounded failed-attempt counters and failed attempt Pods after retries, but active, exhausted, never-successful, terminating, or bare stale success without a current successful Pod fails. CronJob-owned runtime Jobs and their Pods are recognized under the same rules, while unrelated failed or unexpected d0 resources fail. Commands perform no apply, patch, delete, scale, or rollout action. A live `PASS overall` therefore requires this live check to PASS; the offline contract remains `NOT_RUN overall`.

## Verification

`make check` runs the complete repository gate. Deployment tests include positive and negative source overlays, actual Compose/Helm artifact tampering, semantic parity, module pruning, lifecycle/scheduler behavior, report redaction, and catalog ownership/dependency checks. When installed, the real `helm template` and `docker compose config` parsers are exercised; missing executables are explicit test-environment skips, not production-check waivers.
