# Research: Celery, Redis, Beat, and Flower deployment

- **Issue:** davprs/d0#4
- **Research date:** 2026-12-02
- **Documentation checked:** Celery 5.7.0, Flower 2.2.0, current Redis, Docker Compose, and Kubernetes documentation
- **Scope:** primary-source findings and operational constraints only; no d0 implementation or product selection

## Findings at a glance

1. **Redis can fill both Celery roles.** Configure the broker with `broker_url` and, if task state/return values are required, separately configure `result_backend`. No result backend is enabled by default. Using one Redis installation for both roles is supported, but it does not make their retention, availability, or security requirements identical. [S1][S4]
2. **Run worker processes separately from exactly one Beat scheduler for a given schedule.** Beat publishes due tasks; workers execute them. Celery explicitly warns that multiple schedulers for one schedule create duplicate tasks and does not recommend embedded `worker -B` for production. [S2]
3. **Worker scaling and task concurrency are independent of Beat.** Worker replicas may scale horizontally; each worker's pool/concurrency is a separate control. Beat remains a singleton regardless of either setting. [S2][S5]
4. **Flower is optional for task execution but adds monitoring and powerful remote control.** Celery also provides `inspect`, `control`, and `events` commands. If Flower is deployed, run it as a separate service, restrict network exposure, enable authentication, and consider read-only mode when administration is not required. [S6][S10][S11]
5. **A process being alive is not the same as being ready or able to schedule/consume work.** Kubernetes liveness failures restart containers; readiness controls Service traffic. Workers and Beat do not serve ordinary Service traffic, so readiness mainly supplies status/rollout gating for them, while liveness is the remedial signal. [S2][S16]
6. **Persistence is per state class, not a single volume switch.** Redis queue/result keys, Beat's local `celerybeat-schedule`, and Flower's optional state file have different persistence behavior and must be considered separately. [S1][S2][S10]

## 1. Component roles and baseline topology

```text
task producers ──publish──> Redis broker ──consume──> Celery workers
       ▲                         ▲                         │
       │                         │                         ├──write results──> Redis result backend (optional)
       │                    Celery Beat                    └──events/replies──> monitoring clients
       │                 (one per schedule)
       │
       └──────────────query results (if needed)

Flower (optional) ──broker events/remote control──> workers and Celery 5.7+ Beat
```

| Component | Baseline container topology | Reason |
|---|---|---|
| Redis | Independent service with durable storage when queued-task/result survival requires it | It is shared infrastructure, not a worker sidecar. Celery stores broker state in ordinary Redis keys. [S1] |
| Workers | One or more independently scalable worker containers, with unique node names | Workers consume and execute tasks. Multiple workers on one host need distinct node names; targeted inspection also depends on node identity. [S5] |
| Beat | Dedicated container, one active instance for a schedule | A second scheduler for the same schedule can publish duplicates. [S2] |
| Flower | Separate optional web service; internal/restricted access by default | It exposes task data and can issue administrative remote-control operations. [S6][S10] |

For **Docker Compose**, model these as separate services. Use a named volume for Redis data when persistence is required and a separate writable persistent location for Beat's schedule file. Use `depends_on` with `condition: service_healthy` to gate initial startup on Redis health, while recognizing that Compose otherwise waits only for a container to be running, not ready. [S2][S14][S21]

For **Kubernetes**, use separate workload objects: a scalable worker Deployment, a single-replica Beat Deployment, and an optional Flower Deployment behind a restricted Service/Ingress. A self-hosted stateful Redis normally needs persistent volumes and stable storage/identity (commonly via a StatefulSet); a managed Redis service moves those mechanics to the provider. [S17][S19][S20]

These are role boundaries, not a prescribed d0 deployment. Capacity, availability targets, and whether Flower is needed remain open decisions.

## 2. What Redis covers—and what it does not

### Broker and result backend are separate configurations

- The broker URL selects the Redis logical database, for example `redis://:password@hostname:port/db_number`; install Celery's Redis extra for the required client dependencies. [S1]
- Set `result_backend` separately to a Redis URL if task state and return values are needed. Results are disabled by default. [S1][S4]
- Redis broker queues are lists, routing bindings are sets, and unacknowledged messages use transport bookkeeping keys. Results use separate `celery-task-meta-*` keys. Both broker and result backend support key-prefix options. [S1]
- Celery recommends a dedicated Redis instance or database number for the broker when avoiding key collisions. If sharing, configure prefixes deliberately. `FLUSHDB`/`FLUSHALL` destroys broker state; these are not routine maintenance commands for a live queue. [S1]
- Redis Pub/Sub used for Celery fanout/control is delivered only to connected subscribers and is not stored. Therefore broker key persistence does not imply a durable event-history system. [S1]

**Boundary:** using Redis for broker and results does not automatically replace application/business records, Beat's schedule database, or Flower's monitoring-state store. Result tombstones expire after one day by default, subject to `result_expires` and backend behavior. [S4]

### Delivery and redelivery constraints

Redis's Celery visibility timeout defaults to one hour. An unacknowledged task can be redelivered after that interval; Celery specifically warns about repeated execution when ETA/countdown/retry timing exceeds the timeout. Changing it has reliability trade-offs and must be done consistently in all documented settings. [S1]

Consequences for task design:

- A long timeout can delay redelivery after a forcibly terminated worker; a short timeout can cause duplicate execution of long work. [S1]
- Persistence does not provide exactly-once execution. Non-idempotent side effects need an application-level duplicate/overlap strategy where duplicates are unacceptable. This is an inference from Celery's documented duplicate and redelivery cases. [S1][S2]
- `TERM` starts a warm worker shutdown that waits for active tasks. Forced termination can lose executing tasks (unless late acknowledgements apply), so container stop/grace periods need to reflect actual task runtimes and shutdown configuration. [S5]

### Redis persistence and eviction

Celery states that queued-task survival across a Redis restart depends on Redis persistence. Default RDB snapshots can lose writes since the last snapshot; AOF with `appendfsync everysec` narrows the loss window to roughly one second, while `appendfsync always` has a much higher performance cost. Redis also documents RDB+AOF and backup trade-offs. [S1][S7]

Operationally:

- Put RDB/AOF data on durable storage; persistence configured only inside an ephemeral container filesystem does not survive container replacement. This follows from Redis writing its persistence files to its data directory and Kubernetes/Compose volume lifecycles. [S7][S20][S21]
- Prevent unexpected eviction of Celery keys. Celery documents broker failures after key eviction and discusses `maxmemory`/`maxmemory-policy`; memory limits and eviction behavior require explicit review rather than treating Redis as a cache. [S1]
- Persistence is not backup or high availability. Redis separately documents backups and disaster recovery; queued-work recovery objectives and restore testing remain deployment requirements. [S7]

## 3. Beat: singleton, rollout, and schedule state

Celery's requirement is **one scheduler per schedule**, not one per entire Redis server. Separate applications/schedules need clear ownership, but replicas of the same schedule must not run concurrently. [S2]

### Safe scaling and replacement

- Do not add `--beat`/`-B` to every scalable worker. Embedded Beat is convenient only when there will never be more than one worker node and is not recommended for production. [S2]
- Keep Beat in its own single-replica workload; scaling workers does not scale Beat.
- In Kubernetes, `Recreate` is the Deployment strategy that kills existing Pods before creating replacements. The default `RollingUpdate` can temporarily exceed the replica count because of surge behavior, so it needs deliberate constraints rather than assumption. [S17]
- `Recreate` prevents the normal rolling-update overlap within one Deployment; it is not a general distributed fencing mechanism across separately owned workloads or arbitrary failure/partition scenarios. If even rare duplicate dispatch is unacceptable, the required external fencing/leader-election and task idempotency guarantees need an explicit design. This last sentence is an architectural implication, not a Celery feature claim. [S2][S17]
- Sharing `celerybeat-schedule` between two active schedulers is not a documented high-availability lock and does not relax the single-scheduler rule. [S2]

### Beat persistence

The default `PersistentScheduler` stores last-run times in a local `shelve` file named `celerybeat-schedule`; Beat needs a writable current directory or an explicit `--schedule` path. Preserve that file across container replacement if last-run state must survive. Custom schedulers, including a database scheduler, are possible but introduce separate storage semantics. [S2]

Do not infer exactly-once catch-up from preserving this file. Cron missed-run behavior also depends on settings such as `beat_cron_starting_deadline`; tasks may overlap if the previous invocation has not finished, which Celery addresses with task-level locking guidance. [S2][S4]

## 4. Worker scaling, concurrency, and lifecycle

Treat these as separate controls:

1. **Worker instance/replica count:** how many Celery worker processes consume queues.
2. **Per-worker pool and concurrency:** how tasks execute within each worker.
3. **Queue routing:** which worker consumes which queues.

Celery uses the prefork pool by default. `--concurrency` otherwise defaults to the number of available CPUs; Celery 5.7 adds `--concurrency=auto`, which accounts for Linux cgroup CPU quota and affinity for prefork. Celery notes that optimal process counts depend on workload and must be measured. [S5]

Operational controls:

- Give every worker a unique node name for unambiguous inspection and remote control. [S5]
- Size CPU/memory and concurrency for the task mix and container limits; no primary source supplies a universal replica/concurrency formula. Queue depth, task latency, task type, and resource use are candidate inputs for a later autoscaling decision, not an established d0 policy.
- Use warm shutdown (`TERM`) and an orchestrator grace period appropriate for running tasks. Celery 5.5+ offers a time-limited soft-shutdown phase before cold shutdown; cold/hard termination can interrupt tasks and leave application state inconsistent. [S5]
- Configure task time limits where unbounded tasks could occupy a pool indefinitely. [S5]
- Review Redis visibility timeout, acknowledgement behavior, ETA/retry duration, and idempotency together; replica count alone does not improve these semantics. [S1]

## 5. Flower: now or later, exposure, and state

Flower is not required to publish, schedule, or execute tasks. Celery's CLI already supports worker inspection/control and event monitoring. Flower adds a real-time web UI, task/worker history, HTTP API, Prometheus metrics, and administrative operations such as pool resizing, queue changes, revoke/terminate, and shutdown. [S6][S13]

Therefore **deploy now versus defer** depends on whether those monitoring/administration needs justify another internet-facing-capable service and its credentials/state/operations. Deferring it does not remove Celery's core function; deploying it requires the controls below from the outset.

### Exposure and authentication

- Flower listens on port 5555 by default and can bind all interfaces. Keep it off public exposure unless explicitly intended, and restrict the Compose published port or Kubernetes Service/Ingress/network policy accordingly. [S10]
- Enable Basic authentication or a supported OAuth provider plus an allow-list. Authentication is disabled by default. Basic/OAuth configuration includes secrets that need the same secret handling as Redis credentials. [S10][S11]
- `/healthcheck` and `/metrics` are authentication-exempt by default. Flower documents how to protect or disable `/metrics`; network restrictions still matter even when UI authentication is enabled. [S11]
- The Flower API is disabled by default when authentication is not enabled. `FLOWER_UNAUTHENTICATED_API=true` enables it for unauthenticated environments and also permits cross-origin browser reads; this is not a safe substitute for authenticated exposure. [S12]
- `--read-only` disables control operations in UI and API. Use it when observation is the only requirement, but still authenticate: task arguments, results, tracebacks, worker details, and configuration may be sensitive. [S6][S10]
- Flower's `format_task` hook can redact/truncate task arguments, kwargs, and results. Prefer avoiding secrets in task payloads/results rather than relying solely on display filtering. [S10]
- If TLS is terminated at a reverse proxy, configure proxy behavior deliberately; Flower also supports certificate/key settings itself. Authentication without transport protection does not protect credentials in transit. [S10][S11]

### Health and persistence

`/healthcheck` can drive an HTTP liveness/readiness check for the web process. Because it is authentication-exempt, do not expose it beyond the probe/scrape trust boundary. A successful HTTP check should not be represented as proof that every worker or Beat is healthy. [S11][S16]

Flower persistence is **off by default**. With `persistent=True`, Flower saves/reloads state in the file selected by `db`; periodic saving is separately controlled by `state_save_interval`, which defaults to disabled. If monitoring history must survive replacement, this file needs durable storage and backup/retention consideration. It is distinct from Redis result persistence. [S10]

## 6. Health and readiness controls

| Component | Useful signal | Compose implication | Kubernetes implication and caution |
|---|---|---|---|
| Redis | Local Redis `PING` tests the connection and ability to serve data; add persistence/replication indicators appropriate to the deployment. [S22] | A healthy condition can gate initial dependent startup via `depends_on`. [S14] | Redis Pod readiness can gate Redis Service traffic; liveness restarts a failed process. Neither proves Celery queue progress. [S16] |
| Worker | Targeted `celery inspect ping` can test a worker reply; logs/events/stats provide additional operational signals. [S5][S6] | Health can be surfaced and used for startup ordering, but it does not create a load-balancing readiness boundary for queue consumers. | Readiness does not stop broker delivery because workers are not Service-routed HTTP endpoints. Liveness restarts on repeated failure. [S16] |
| Beat | Celery 5.7+: enable `beat_enable_remote_control` and target `celerybeat@hostname` with `inspect ping`; older versions need a different local/process/tick signal. [S2][S3] | Keep exactly one instance even if health checks automate restart. | Celery recommends liveness for actual remediation; readiness only exposes status/gates rollouts because Beat serves no traffic. [S2] |
| Flower | HTTP `/healthcheck` for the web process. [S11] | Check the container HTTP listener, not the health of the whole Celery cluster. | Liveness can restart the web process; readiness can remove an unready Flower Pod from its Service. [S16] |

### Broker-dependent probe warning

Worker and Beat `inspect ping` use remote control through the broker. Celery's Beat documentation explicitly warns that a broker outage fails the probe and can cause a cluster-wide restart storm if thresholds are careless. Its example uses a longer timeout, startup delay, period, and failure threshold rather than aggressive one-second checks. [S2][S5]

For Celery 5.7+ Beat:

- The default node name is `celerybeat@hostname`; use `--hostname` when necessary to make it unique.
- Set a timeout long enough to establish a broker connection; the CLI default is one second.
- Beat stops answering after the scheduler falls behind `beat_remote_control_max_tick_age`, so a reply is tied to scheduler progress, not just a living thread.
- If Beat's remote-control connection permanently gives up, restarting Beat is the documented recovery; meanwhile the scheduler may continue firing tasks.
- A local heartbeat-file alternative avoids broker-induced restarts but requires a custom scheduler/tick mechanism and only checks the local process. [S2][S3]

For all Kubernetes containers, use a startup probe when slow initialization could otherwise trip liveness. Startup probes delay liveness/readiness enforcement until startup succeeds; size `failureThreshold * periodSeconds` for worst-case startup. [S16]

## 7. Secrets and task-execution security

### Secret handling

- **Compose:** top-level secrets explicitly granted to each service are mounted at `/run/secrets/<secret_name>`, allowing per-service file permissions. Docker warns that environment variables are broadly visible and can leak in debug logs. The `_FILE` pattern is an image convention, not automatic Compose behavior; the entrypoint/application must actually read the mounted file. [S15]
- **Kubernetes:** Secrets can be mounted as volumes or exposed as environment variables. They are base64-encoded and **unencrypted at rest by default** unless encryption is configured. Apply least-privilege RBAC, restrict Secret watch/list access, and consider external secret management where appropriate. [S18]
- Give Redis, Flower, and application credentials only to containers that require them. Do not bake them into images, source, or committed Compose/manifests. Prefer mounted files where the application supports them; otherwise use the platform's supported environment injection and protect its access/logging accordingly. [S15][S18]

### Broker, transport, and permissions

Celery says to treat Celery as an unsafe component and guard the broker from unwanted access because workers trust broker data by default. Use network allow-lists/firewalls and broker transport TLS where supported. [S6]

Redis provides ACL users, command/key permissions, and optional TLS. Apply least privilege to distinct clients where practical, restrict administrative commands, and validate the exact command set against the Celery version/workload. Celery 5.7's Redis chord handling, for example, additionally documents `EVALSHA`, `SCRIPT LOAD`, `SISMEMBER`, and `SADD` requirements. [S1][S8][S9]

### Task and serializer boundary

- Keep accepted task/result serializers restricted (for example JSON); pickle is inherently insecure with untrusted or unauthenticated clients. [S6]
- Celery's `auth` serializer can authenticate signed messages, but **does not encrypt message contents**; confidentiality needs separate transport/content protection. [S6]
- Tasks run with the worker's filesystem, device, network, and OS privileges. Use container least privilege/non-root execution, minimal mounts/capabilities, and egress restrictions appropriate to the tasks; Celery specifically notes that tasks inherit worker network access. [S6]
- Treat Flower and any task-producing web application as privileged clients: either can affect what workers execute. Flower's administrative capabilities and Celery's warning about arbitrary messages make credential and network boundaries essential. [S6][S10]

## 8. State and persistence checklist

| State | Default location/behavior | Restart implication | Required design question |
|---|---|---|---|
| Queued and unacknowledged tasks | Redis broker keys | Survival depends on Redis persistence and durable data storage; eviction/flush can remove work. [S1] | What task-loss and recovery-window is acceptable? |
| Task results | Optional Redis result-backend keys | Subject to Redis persistence plus result expiry; one-day default. [S1][S4] | Are results ephemeral status or must history live elsewhere? |
| Beat last-run times | Local `celerybeat-schedule` file by default | Lost with an unreplaced ephemeral filesystem; preserve explicitly if required. [S2] | What missed-run/catch-up behavior is intended after downtime? |
| Worker revoked-ID state | In memory by default; optional worker `--statedb` | All-worker restart loses in-memory revokes unless persisted. [S5] | Is persistent revoke state required? |
| Flower task/worker view | In memory; optional file in persistent mode | Default restart loses Flower's accumulated view; periodic saving is separately configured. [S10] | Is monitoring history required, and for how long? |
| Celery Pub/Sub events | Delivered to connected subscribers; not stored | Broker persistence does not replay disconnected monitoring events. [S1] | Is an external metrics/event archive needed? |

## 9. Questions surfaced for later product/design decisions

These cannot be answered from the upstream documentation alone:

1. Which Celery and Flower versions will be pinned? Beat's built-in remote-control health check and worker `--concurrency=auto` require Celery 5.7; older versions need alternatives. [S2][S5]
2. Is Redis expected to hold both broker and results, and must either share infrastructure with other application data? What isolation, availability, and recovery objectives apply? [S1]
3. What are the task duration, ETA/retry, acknowledgement, idempotency, and maximum-shutdown-time envelopes? These determine visibility timeout, pool choice, concurrency, and grace periods. [S1][S5]
4. Is duplicate periodic dispatch merely undesirable or strictly forbidden during rollout/node/network failures? The latter needs guarantees beyond a normal single-replica Deployment. [S2][S17]
5. After Beat downtime, should missed cron runs execute once, be skipped, or follow a deadline? What task-level overlap policy is required? [S2][S4]
6. Is Flower needed immediately for UI/API/metrics/administration, or are CLI inspection and existing metrics sufficient initially? Who may view task payloads or issue control operations? [S6][S10]
7. Must Flower/result/monitoring history survive restarts, and what retention/redaction policy applies to task arguments, results, exceptions, and metrics? [S4][S10][S13]
8. Which secret mechanism and TLS termination points are available in the target Compose/Kubernetes environments, and can each application consume file-mounted credentials without exposing them in command lines or logs? [S10][S15][S18]
9. What worker scaling signal and per-worker concurrency targets are supported by measured workload rather than CPU count alone? [S5]

## Primary sources

All sources below were retrieved on 2026-12-02.

- **[S1]** Celery 5.7.0, [Using Redis](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html) — broker/result configuration, key layout, visibility timeout, persistence, sharing, eviction.
- **[S2]** Celery 5.7.0, [Periodic Tasks](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html) — single scheduler, embedded Beat warning, schedule file, missed runs, Beat health checks.
- **[S3]** Celery 5.7.0, [Configuration: Beat settings](https://docs.celeryq.dev/en/stable/userguide/configuration.html#std-setting-beat_enable_remote_control) — remote-control node naming, timeouts, tick age, broker retry behavior.
- **[S4]** Celery 5.7.0, [Configuration and defaults](https://docs.celeryq.dev/en/stable/userguide/configuration.html) — result backend disabled by default, result expiry, cron deadline, worker settings.
- **[S5]** Celery 5.7.0, [Workers Guide](https://docs.celeryq.dev/en/stable/userguide/workers.html) — unique names, concurrency, remote control, persistent revokes, shutdown, time limits.
- **[S6]** Celery 5.7.0, [Monitoring and Management Guide](https://docs.celeryq.dev/en/stable/userguide/monitoring.html) and [Security](https://docs.celeryq.dev/en/stable/userguide/security.html) — CLI/Flower capabilities, events, broker trust, serializers, signing, worker privileges.
- **[S7]** Redis, [Persistence](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/) — RDB/AOF durability, fsync, backup and disaster recovery.
- **[S8]** Redis, [ACL](https://redis.io/docs/latest/operate/oss_and_stack/management/security/acl/) — users, command and key permissions.
- **[S9]** Redis, [TLS](https://redis.io/docs/latest/operate/oss_and_stack/management/security/encryption/) — transport encryption and certificate configuration.
- **[S10]** Flower 2.2.0, [Configuration](https://flower.readthedocs.io/en/latest/config.html) — binding, authentication options, read-only, redaction hook, TLS, persistent state.
- **[S11]** Flower 2.2.0, [Authentication](https://flower.readthedocs.io/en/latest/auth.html) and [Running behind a reverse proxy](https://flower.readthedocs.io/en/latest/reverse-proxy.html) — auth methods, health/metrics exemptions, proxy deployment.
- **[S12]** Flower 2.2.0, [API Reference](https://flower.readthedocs.io/en/latest/api.html) — unauthenticated API default and CORS warning.
- **[S13]** Flower 2.2.0, [Prometheus Integration](https://flower.readthedocs.io/en/latest/prometheus-integration.html) — metrics endpoint and exported worker/task metrics.
- **[S14]** Docker Compose, [Control startup and shutdown order](https://docs.docker.com/compose/how-tos/startup-order/) — `depends_on`, `service_started`, and `service_healthy`.
- **[S15]** Docker Compose, [Manage secrets securely](https://docs.docker.com/compose/how-tos/use-secrets/) — per-service file-mounted secrets and environment-variable risks.
- **[S16]** Kubernetes, [Liveness, Readiness, and Startup Probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) — restart, Service traffic, and startup behavior.
- **[S17]** Kubernetes, [Deployments](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/) — `Recreate`, rolling updates, surge/availability.
- **[S18]** Kubernetes, [Good practices for Secrets](https://kubernetes.io/docs/concepts/security/secrets-good-practices/) — default encryption state, volume/environment use, RBAC.
- **[S19]** Kubernetes, [StatefulSets](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/) — stable identity and persistent storage for stateful workloads.
- **[S20]** Kubernetes, [Persistent Volumes](https://kubernetes.io/docs/concepts/storage/persistent-volumes/) — storage lifecycle independent of an individual Pod/container.
- **[S21]** Docker Compose, [Quickstart: persist data with named volumes](https://docs.docker.com/compose/gettingstarted/#step-5-persist-data-with-named-volumes) — Redis `/data`, container writable layers, and named-volume persistence.
- **[S22]** Redis, [`PING`](https://redis.io/docs/latest/commands/ping/) — connection liveness and ability-to-serve-data check.
