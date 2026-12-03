# Throwaway prototype: shared Compose and Helm deployment architecture

> **Status:** throwaway LOGIC prototype for [davprs/d0#13](https://github.com/davprs/d0/issues/13). This is not a production generator, a deployable Compose/Helm artifact, or an accepted architecture. The issue remains open for user confirmation.

## Question and artifacts

Can one declarative, module-owned service/resource/job model preserve the same topology, initialization, health, persistence, exposure, security, backup, and restore semantics in Docker Compose and Helm?

- **`index.html`** — self-contained logic explorer. Double-click it; no server, package install, or network is needed. The embedded JSON catalog and pure JavaScript module drive both target views, all controls, and the guided scenarios. State is in memory and resets on reload.
- **`deployment-model.json`** — rough machine-readable catalog. It is the same JSON embedded in the HTML; it describes semantics rather than real image coordinates, secret values, or YAML templates.
- **`DECISION.md`** — draft decision, boundaries, and genuinely unresolved product choices.

The explorer shows the complete current configuration and runtime, service health/dependencies, initialization attempts, retained volumes, backup generations, cold-SILO state, isolated restore state, action failures, and shared semantic assertions. Invalid states are retained and highlighted rather than silently repaired.

### Guided scenarios

1. Minimal runnable app.
2. Full SSR with all services.
3. Unchanged static Angular after starting from SSR.
4. External S3 with no bundled SILO service, volume, initialization, or backup.
5. Failed initialization followed by bounded idempotent recovery.
6. Cold-SILO backup, blocked writes, restart, and isolated restore/reconciliation.
7. Contradictory modules, singleton scaling, unsafe management exposure, and forbidden production relaxations.

## Concise topology and equivalent meanings

The active module selects whole service/resource/job contributions. “Stateful” means one replica only; this model makes **no HA/DR claim**.

| Module | Shared service/resource | Docker Compose meaning | Helm meaning | Important shared constraint |
|---|---|---|---|---|
| Always | Nginx edge | Only intended published application entrypoint; internal upstreams | Deployment + entry Service/Ingress; restrictive NetworkPolicies | Static mode serves unchanged Angular browser files; SSR mode proxies to Node. Only intended application/auth routes are public. |
| SSR only | Angular Node SSR | Internal Node service | Deployment + internal Service | Independently scalable; absent in static mode. |
| Always | Flask API | Gunicorn service on internal networks | Deployment + internal Service | Production WSGI, manual scaling, trusted-proxy handling, no direct-backend bypass. |
| Always / auth | Application / Keycloak PostgreSQL | Separate single services and named volumes | Separate one-replica StatefulSets and retained PVCs | Dedicated databases; health precedes initialization; each has online `pg_dump` + globals backup. |
| Always / Celery | Application / Celery Redis | Separate single services and named volumes | Separate one-replica StatefulSets and retained PVCs | RDB + AOF everysec; broker/result separation; no silent queue-key eviction or HA claim. |
| Auth | Keycloak | Internal service; restricted admin access | Deployment + internal Service; restricted admin Service | Intended auth routes may be proxied by Nginx; admin remains internal/localhost/port-forward or authenticated + nonempty allowlist. |
| Celery | Workers | Independently scaled service, conservative process health | Independently scaled Deployment, conservative probes | Readiness is not queue-delivery control; no backlog-based liveness restart; late ack and six-minute warm-shutdown contract from #19. |
| Scheduling | Exactly one Beat | One service + retained schedule volume | One Recreate Deployment + retained schedule PVC | Never embedded in workers or scaled. Recreate is not distributed fencing. |
| Flower | Read-only observer | Internal/restricted service, no named volume | Internal/restricted Deployment, no PVC | Authentication required if exposed; history and revoke/event state are restart-ephemeral. |
| Bundled SILO | Single-node object storage | One service + retained named volume | One-replica StatefulSet + retained PVC | Bucket/policy initialization; cold backup quiesces writes and stops/restarts SILO. Console is restricted. |
| Backups | Separate restic repository | Retained named repository volume + one-shot runners | Retained repository PVC + CronJobs | Encrypted, separate from every source, finite retention/prune/checks and alerts. |

All services carry symbolic image refs, environment/secret refs, explicit startup/readiness/liveness signals, resources, non-root/least-privilege security context, exposure, and target meanings. Production requires digest pins, resource requests/limits, verified TLS, no source bind mounts or debug behavior, internal networks/NetworkPolicies, and external env/mounted-file/Kubernetes Secret delivery. Applications need no Vault SDK. Local relaxations exist only in explicit local overlays.

## Initialization ordering

Initialization jobs are idempotent, bounded to three attempts in this explorer, and remain visibly failed when they fail. A dependency starting is not equivalent to a dependency becoming healthy or initialized.

1. **Infrastructure health:** application PostgreSQL and Redis are healthy. If enabled, Keycloak PostgreSQL, Celery Redis, and SILO become healthy independently.
2. **Database jobs:** `init-app-database` applies application roles/schema/migrations after application PostgreSQL health. `init-keycloak-database` applies Keycloak roles/schema after its dedicated PostgreSQL health; Keycloak waits for this job.
3. **Configuration jobs:** `init-keycloak-realm` runs after Keycloak readiness. `init-silo` creates/reconciles buckets and policies after SILO health.
4. **Dependents:** Flask and workers wait for every active database, realm/client, and storage job their modules require. Beat waits for workers/Celery Redis; Nginx waits for Flask and the active frontend dependency.
5. **Target equivalence:** Compose uses one-shot `service_completed_successfully` dependencies plus health conditions where needed. Helm uses explicitly orchestrated Jobs and readiness gates. Neither target treats `depends_on` alone as a health claim.

A failed job blocks downstream readiness. Retry reruns the same idempotent operation with bounded backoff; the explorer keeps the previous failure/attempt information visible after recovery.

## Backup and restore ordering

Backups are independent of Celery Beat. The default is **daily at 02:00 UTC**, configurable in overlays. Helm uses one CronJob per contribution with `concurrencyPolicy: Forbid`, UTC, and a starting deadline; Compose uses one-shot backup runners owned by an explicit local scheduler. Missed runs and failures alert rather than disappearing.

1. **Online PostgreSQL:** for every active application/Keycloak PostgreSQL, run `pg_dump` plus globals and send the encrypted restic snapshot to the separate repository. These contributions do not require stopping their database.
2. **Cold bundled SILO:** block normal storage writes, quiesce and stop SILO, archive the SILO volume, then restart SILO and re-enable writes. External S3 contributes no SILO backup.
3. **Repository maintenance:** apply 30 daily generations, prune and checks, and expose failure/missed-run alerts. The repository is never a source volume. An absent off-site copy is a warning, not hidden DR.
4. **Isolated restore:** restore only to an isolated Compose project or Kubernetes namespace, suppress public exposure and outbound notifications/integrations, leave normal services unchanged, and complete explicit verification/reconciliation. There is **no cross-resource atomic snapshot claim**.

## Lifecycle contract represented by the model

These are proposed Makefile/CLI semantics only; no implementation is included:

- one-command local startup for the selected profile, with required initialization before readiness;
- module-conditional initialization, worker, Beat, Flower, SILO, backup, and isolated-restore targets, emitted only when their contribution is active;
- explicit user-owned production overlays and pre-start production checks;
- non-destructive stop/down by default, with volume/PVC deletion as a separate explicit opt-in;
- post-handoff changes through overlays and redeployment, never project regeneration.

The explorer’s “minimal” selection is an illustrative static + Flask + application PostgreSQL/Redis profile, not a settled product definition. See `DECISION.md` for that and other unresolved choices.
