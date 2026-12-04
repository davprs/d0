<!-- SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Contributing to d0

## Development setup

Install `uv`, then run:

```sh
uv sync --frozen
make check
```

`make check` validates policy records, REUSE licensing, formatting, lint, strict types, tests, and wheel/sdist builds. Before submitting a pull request, also run `make check-dco BASE_REF=origin/main`.

Run `make acceptance-check` to exercise the canonical real-application Expected Matrix and its generator-matrix companion through the real adapter, including deterministic generation/pruning, exact result aggregation, and redacted ignored evidence. `acceptance/fixture-matrix.json` and the fixture adapter prove harness behavior only; they are not real application acceptance. See [`docs/acceptance.md`](docs/acceptance.md) for versioned manifest/result schemas, exhaustive shard commands, the #31 generation adapter, and ownership-safe Compose/Kubernetes helpers. Never aggregate sampled shards, retry assertion failures, quarantine required checks, or mark pruned checks as passed.

The review gate requires the authenticated [GitHub CLI](https://cli.github.com/) and a pull request whose current head has an independent maintainer approval:

```sh
gh auth login
make check-review REPO=davprs/d0 PR_NUMBER=<number> HEAD_SHA=$(git rev-parse HEAD)
```

Together, these documented commands cover all local and pull-request governance checks. The review command is expected to fail until the independent approval exists; never replace it with self-approval.

## Contribution license and DCO

Contributions use Apache-2.0 inbound=outbound. There is no CLA or copyright assignment. You must have the right to submit your work and agree to the [Developer Certificate of Origin 1.1](https://developercertificate.org/):

> By making a contribution to this project, I certify that the contribution is my original work or that I have the right to submit it under the open source license indicated in the file, and that I understand the contribution and project are public.

Sign every non-merge commit with your real name and an email address you control:

```sh
git commit --signoff
```

The required trailer is `Signed-off-by: Name <email>`. CI rejects missing sign-offs. Do not sign for work you are not authorized to submit.

## Review and decision gates

Every contribution requires all applicable checks and at least one current-head approval from an independent maintainer. An author's own approval never counts. Required evidence cannot be waived through `continue-on-error`, a permanent ignore, or reviewer comments alone.

Catalog, security-policy, licensing, release, compatibility, and agent-workflow changes require an ADR or equivalent durable decision. Module admission must include dependency/variant rules, resource and artifact ownership, mergers, security/privacy behavior, configuration, Compose/Helm semantics, tests, documentation, notices, SBOM/scan declarations, and expected-matrix changes.

Research and prototype branches are evidence, not a review exemption. Promote their ideas through reviewed implementation changes rather than merging throwaway artifacts wholesale.

## Source provenance and notices

Preserve upstream copyright, license, NOTICE, and modification markings. Record copied-source origin, exact revision, local changes, and license in the module's provenance metadata. Generated notices must reflect retained artifacts only. Uncertain or incompatible copied source blocks admission pending human review; SBOM license fields and automated checks do not establish legal compliance.

## Safety and tests

Never commit credentials, private keys, tokens, real production configuration, personal data, or acceptance evidence containing secrets. Use nonsecret examples and ignored local files. Add positive and negative tests for changed behavior and run the affected Compose/Helm/browser checks where applicable. Required flaky checks must be fixed rather than retried or quarantined into success.

Deployment contributions use the shared catalog and typed overlays in [`docs/deployment.md`](docs/deployment.md). Target-specific behavior must preserve the same semantics and be tested against actual rendered artifacts, including negative drift cases. Offline `NOT_RUN` evidence and unavailable local executables are not production waivers; requested live failures remain failures.

Participation is governed by the [Code of Conduct](CODE_OF_CONDUCT.md). Suspected vulnerabilities follow [SECURITY.md](SECURITY.md), not public issues.
