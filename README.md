# d0

An opinionated AI-assisted project to quickly spin up your on-prem web service.

> **Status:** the implementation blueprint is complete and repository foundations are under development. d0 remains an unsupported `0.x` development package; no generator or stable release is available yet.

d0 is implementing a versioned `d0.yaml` Project Profile, a deterministic Python generation engine, a thin CLI, and a coding-agent skill. The first-release scope covers selectable Angular UI variants, Flask, PostgreSQL, Keycloak, Redis/Celery, optional S3-compatible storage with bundled SILO and non-stopping backups, Prometheus/Grafana observability, consent-gated Matomo analytics, Nginx, Docker Compose, Helm, and security-conscious CI.

The accepted decisions are recorded in [`docs/adr/`](docs/adr/), with shared terminology in [`GLOSSARY.md`](GLOSSARY.md). Implementation is tracked in [issue #29](https://github.com/davprs/d0/issues/29).

## Development

Install [uv](https://docs.astral.sh/uv/), then reproduce the local source and package checks:

```sh
uv sync --frozen
make check
```

The package currently provides only an explicitly unsupported development entry point. It does not generate projects. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for DCO, independent-review, provenance, and acceptance requirements, and [`SECURITY.md`](SECURITY.md) for private vulnerability reporting and support boundaries.

## Website

The static explainer site lives in [`site/`](site/) and is deployed to **https://davprs.github.io/d0/** by [`.github/workflows/pages.yml`](.github/workflows/pages.yml).

To preview it locally:

```sh
python3 -m http.server 4173 --directory site
```

Then open <http://localhost:4173>. No build step or runtime dependencies are required. Changes to `site/**` or the Pages workflow on `main` trigger a new deployment; a deployment can also be started manually from the Actions tab.
