# d0

An opinionated AI-assisted project to quickly spin up your on-prem web service.

> **Status:** the generator and deployment foundations are implemented. d0 remains an unsupported `0.x` development package. It currently generates core fixture repositories only; application Module Packs and a stable release are not available.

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
  name: fixture-demo
modules:
  - web
  - postgres
```

```sh
uv run d0 catalog
uv run d0 normalize d0.yaml
uv run d0 generate d0.yaml generated-fixture
```

The destination must be absent or an existing empty directory. Generation renders in memory, writes a private sibling staging tree, and atomically renames it into place; validation, merge, or write failures leave no partial destination. Resolution deterministically produces a **Resolved Profile**, a generation input distinct from the user's version-free Project Profile. It records independent schema and pack-format versions, dependency-closed modules, release coordinates, and exact release-owned dependency locks. Profile fields for dependency versions, secrets, environment overlays, or design guidance are rejected.

The bundled `core`, `web`, `worker`, database-variant, and cache-variant packs are realistic **fixtures for testing the engine**, not Angular, Flask, or deployable application implementations. Their source, tests, configuration, notices, CI jobs, and documentation are pruned as one dependency-closed unit. The bundled `expected-matrix.json` identifies all 17 unique valid fixture configurations; repository tests double-generate each one, assert positive and negative pruning, and execute every generated pack check referenced by `acceptance/modules.yaml`.

Run `make acceptance-check` for the synthetic and real generator-fixture acceptance matrices and see [`docs/acceptance.md`](docs/acceptance.md) for their public JSON/CLI interfaces. The typed deployment catalog, overlays, Compose/Helm renderers, lifecycle helpers, and production audits are documented in [`docs/deployment.md`](docs/deployment.md). See [`CONTRIBUTING.md`](CONTRIBUTING.md) for DCO, independent-review, provenance, and acceptance requirements, and [`SECURITY.md`](SECURITY.md) for private vulnerability reporting and support boundaries.

## Website

The static explainer site lives in [`site/`](site/) and is deployed to **https://davprs.github.io/d0/** by [`.github/workflows/pages.yml`](.github/workflows/pages.yml).

To preview it locally:

```sh
python3 -m http.server 4173 --directory site
```

Then open <http://localhost:4173>. No build step or runtime dependencies are required. Changes to `site/**` or the Pages workflow on `main` trigger a new deployment; a deployment can also be started manually from the Actions tab.
