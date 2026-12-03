# d0

An opinionated AI-assisted project to quickly spin up your on-prem web service.

> **Status:** d0 is currently a public implementation blueprint, not a released generator. Research, decisions, and prototypes are being developed publicly.

d0 is designing a versioned `d0.yaml` Project Profile, a deterministic Python generation engine, a thin CLI, and a coding-agent skill. The first-release vision covers selectable Angular UI variants, Flask, PostgreSQL, Keycloak, Redis/Celery, optional S3-compatible storage with bundled SILO, Prometheus/Grafana observability, consent-gated Matomo analytics, Nginx, Docker Compose, Helm, and security-conscious CI.

## Website

The static explainer site lives in [`site/`](site/) and is deployed to **https://davprs.github.io/d0/** by [`.github/workflows/pages.yml`](.github/workflows/pages.yml).

To preview it locally:

```sh
python3 -m http.server 4173 --directory site
```

Then open <http://localhost:4173>. No build step or runtime dependencies are required. Changes to `site/**` or the Pages workflow on `main` trigger a new deployment; a deployment can also be started manually from the Actions tab.
