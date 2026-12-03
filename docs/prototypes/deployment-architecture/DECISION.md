# DECISION DRAFT — shared deployment architecture

**Ticket:** [davprs/d0#13](https://github.com/davprs/d0/issues/13)

**Status:** proposed for user confirmation; not accepted and not merged

**Artifact:** `prototype/deployment-architecture` throwaway branch

## Provisional answer

Use **one declarative module-owned catalog of services, volumes/resources, initialization Jobs, and backup contributions** as the only topology and lifecycle source. A future implementation may render Docker Compose and Helm from that catalog, but both renderers must satisfy the same semantic assertions. The profile selects portable modules; user-owned local/production overlays supply endpoints, origins, resources, schedules, retention, allowlists, trusted proxies, and secret references. Post-handoff changes use overlays and redeployment, not regeneration.

The prototype supports this answer by making the following visible in one state model:

- static Angular and SSR are different Nginx contributions, not different application builds with hidden behavior;
- application and Keycloak PostgreSQL, and application and Celery Redis, are dedicated;
- workers scale independently, Beat is exactly one when enabled, Flower is read-only and ephemeral, and bundled SILO is single-node;
- initialization success gates dependent readiness, with bounded visible retries and target-specific orchestration but identical meaning;
- public application traffic passes through intended Nginx routes, direct backend access is denied, and management exposure is restricted;
- every retained application/Keycloak PostgreSQL and bundled SILO has a backup contribution to a separate encrypted restic repository;
- cold SILO backup blocks writes and restarts SILO, while restore is isolated, privacy-suppressed, reconciled, and non-atomic across resources;
- external S3 removes every bundled SILO contribution rather than leaving an unused service, volume, job, or backup behind.

The HTML does not render YAML. It demonstrates the data shape and transitions only. A later implementation must validate the actual rendered Compose and Helm artifacts against the same assertions, including offline and production-like runtime checks where applicable.

## Fixed boundaries embodied in the draft

- Production WSGI for Flask; Nginx serves unchanged static Angular browser files or proxies to Node SSR.
- Stateful services and SILO are single-replica; Beat never scales. Nginx, Node SSR, Flask, and workers scale manually. No autoscaler, HA, or DR claim.
- Flower has no persistent volume. Beat schedule, PostgreSQL, Redis, SILO, and separate restic repository volumes are explicit and retained by default.
- Compose initialization uses one-shot completion dependencies plus real health conditions. Helm uses explicitly orchestrated Jobs. `depends_on` alone is never considered sufficient.
- Startup/readiness/liveness signals fit each service. Worker/Beat probes do not invent HTTP endpoints, control queue delivery, or restart on backlog.
- Production pins images, disables development behavior/source mounts, applies non-root least privilege, resources, network restrictions, and verified TLS. Secret delivery needs no application Vault SDK.
- Backups run daily at configurable 02:00 UTC by default, retain 30 daily generations, prune/check, alert, and remain independent of Celery Beat. Helm uses `Forbid` and a deadline.
- Local startup is one command and module-conditional targets expose only active operations. Stop/down is non-destructive by default.

## Genuinely unresolved product choices

These are deliberately **not** silently settled by the prototype:

1. **Minimal module baseline.** The explorer uses static Angular + Flask + application PostgreSQL/Redis with auth, Celery, and object storage off. Whether d0’s supported “minimal runnable app” should instead require Keycloak or an object-storage module remains a product choice.
2. **Concrete management exposure matrix.** The safe rule is settled (internal/localhost/port-forward by default; otherwise authenticated with a nonempty allowlist), but the exact Keycloak admin, Flower, SILO Console, metrics, and backup/restore exposure options for local versus production still need an explicit per-interface decision.
3. **Compose periodic scheduler ownership.** The shared model needs one-shot Compose backup runners independent of Beat. The supported owner of the daily local schedule—user invocation, host cron/systemd timers, or another explicitly documented scheduler—remains an operations/product decision. No scheduler is implemented here.
4. **Restore granularity and reconciliation authority.** The explorer restores a completed source set only to demonstrate isolation. Whether normal restore verification is per-resource or coordinated across resources, the exact privacy-suppression/reconciliation checklist, and who may approve any later promotion remain unresolved. Neither path may imply a cross-resource atomic snapshot.
5. **External S3 protection expectations.** d0 emits no bundled-SILO backup for external S3. It remains to decide whether production checks merely document provider/user-owned object protection or explicitly warn when versioning, replication, or an external backup statement is absent.
6. **Cold-SILO maintenance budget.** The schedule is configurable, but acceptable write-downtime windows, missed-window policy, and any user-facing maintenance notification requirement have not been selected. The model does not invent an RPO/RTO.

Resource values and image coordinates in the JSON are placeholders or `PIN_REQUIRED` markers, not chosen production defaults. Those belong in validated overlays and implementation work rather than being inferred from this prototype.

## Confirmation requested

Confirm or amend the single-catalog semantic model and the unresolved choices above before any production generator or deployment implementation begins. This throwaway branch must remain unmerged; issue #13 stays open pending that confirmation.
