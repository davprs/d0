# d0

An opinionated AI-assisted project to quickly spin up your on-prem web service.

> **Status:** d0 is an unsupported `0.x` development package. The bundled release contains Angular/Flask/PostgreSQL/Redis application packs, optional Prometheus/Grafana/Matomo packs, and the shared deployment engine; complete integrated runtime acceptance and a stable release are not yet available.

d0 is implementing a versioned `d0.yaml` Project Profile, a deterministic Python generation engine, a thin CLI, and a coding-agent skill. The first-release scope covers selectable Angular UI variants, Flask, PostgreSQL, Keycloak, Redis/Celery, optional S3-compatible storage with bundled SILO and non-stopping backups, Prometheus/Grafana observability, consent-gated Matomo analytics, Nginx, Docker Compose, Helm, and security-conscious CI.

The accepted decisions are recorded in [`docs/adr/`](docs/adr/), with shared terminology in [`GLOSSARY.md`](GLOSSARY.md). Implementation is tracked in [issue #29](https://github.com/davprs/d0/issues/29).

## Development

Install [uv](https://docs.astral.sh/uv/), then reproduce the local source and package checks:

```sh
uv sync --frozen
make check
```

The development CLI provides `normalize`, `generate`, and `catalog` commands. A Project Profile selects identity and features only:

```yaml
# d0.yaml
schema_version: 1
project:
  name: minimal-demo
modules:
  - api
  - angular-static
  - postgres
  - redis
```

```sh
uv run d0 catalog
uv run d0 normalize d0.yaml
uv run d0 generate d0.yaml generated-app
```

The destination must be absent or an existing empty directory. Generation renders in memory, writes a private sibling staging tree, and atomically renames it into place; validation, merge, or write failures leave no partial destination. Resolution deterministically produces a **Resolved Profile**, a generation input distinct from the user's version-free Project Profile. It records independent schema and pack-format versions, dependency-closed modules, release coordinates, and exact release-owned dependency locks. Profile fields for dependency versions, secrets, environment overlays, or design guidance are rejected.

The bundled `core`, `api`, `angular-static`, `postgres`, and `redis` packs generate the minimal runnable application. Angular uses Spartan NG and is served as production output by Nginx with an enforced external-script CSP; bytes remain unchanged except for the single declared Matomo site-ID meta substitution when that module is retained. Flask/Gunicorn exposes code-first OpenAPI under `/api/v1`, RFC 9457 errors, health/readiness, and real SQLAlchemy CRUD when PostgreSQL is selected. PostgreSQL includes separate roles, Alembic migrations, persistent volumes, online encrypted restic backups, finite retention, and isolated restore tooling. Redis is authenticated and persistent; selecting it does not add Celery or another worker. Optional Prometheus adds bounded route/status metrics, fixed service probes, finite retention, and failure rules; Grafana depends on Prometheus and adds authenticated, code-provisioned dashboards with an independent secret key in both auth modes. Independent Matomo adds a dedicated MariaDB, scheduled archiving/retention/backup operations, isolated suppressed restores, and same-origin standard-tracker integration that emits no analytics requests or cookies before explicit opt-in. Management interfaces remain internal; no telemetry option disables required PostgreSQL backup/failure checks.

The earlier fixture-only `web`, `worker`, `sqlite`, `cache-memory`, and `cache-redis` packs were superseded and removed rather than retained as dead examples. The bundled configuration metadata identifies the dependency-valid minimal module set. Repository tests double-generate representative entries, verify release locks and structured contributions, and assert positive and negative pruning. The acceptance generator double-generates and prunes every entry. The canonical Expected Matrix and generator-matrix companion register real generated checks and opt-in live Compose/Kubernetes runtime checks through the real generator adapter; synthetic fixture matrices remain separate harness tests.

Run `make acceptance-check` for the synthetic and real generator-fixture acceptance matrices and see [`docs/acceptance.md`](docs/acceptance.md) for their public JSON/CLI interfaces. The typed deployment catalog, overlays, Compose/Helm renderers, lifecycle helpers, and production audits are documented in [`docs/deployment.md`](docs/deployment.md). See [`CONTRIBUTING.md`](CONTRIBUTING.md) for DCO, independent-review, provenance, and acceptance requirements, and [`SECURITY.md`](SECURITY.md) for private vulnerability reporting and support boundaries.

## Website

The static explainer site lives in [`site/`](site/) and is deployed to **https://davprs.github.io/d0/** by [`.github/workflows/pages.yml`](.github/workflows/pages.yml).

To preview it locally:

```sh
python3 -m http.server 4173 --directory site
```

Then open <http://localhost:4173>. No build step or runtime dependencies are required. Changes to `site/**` or the Pages workflow on `main` trigger a new deployment; a deployment can also be started manually from the Actions tab.
