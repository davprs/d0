# d0

An opinionated AI-assisted project to quickly spin up your on-prem web service.

> **Status:** d0 is currently a public implementation blueprint, not a released generator. Follow the [project map](https://github.com/davprs/d0/issues/1) for research, decisions, and prototypes.

d0 is designing a versioned `d0.yaml` Project Profile, a deterministic generation engine, a CLI, and a coding-agent skill. The first-release vision covers Angular, Flask, PostgreSQL, Keycloak, Redis/Celery, Nginx, Docker Compose, Helm, and security-conscious CI.

## Website

The static explainer site lives in [`site/`](site/) and is deployed to **https://davprs.github.io/d0/** by [`.github/workflows/pages.yml`](.github/workflows/pages.yml).

To preview it locally:

```sh
python3 -m http.server 4173 --directory site
```

Then open <http://localhost:4173>. No build step or runtime dependencies are required. Changes to `site/**` or the Pages workflow on `main` trigger a new deployment; a deployment can also be started manually from the Actions tab.
