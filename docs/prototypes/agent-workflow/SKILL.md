---
name: d0
description: Generate and customize a d0 web-project foundation from a Project Profile, including module/variant interviews, deterministic CLI planning and generation, optional design.md appearance changes, initialization, acceptance, and final handoff. Use when creating or modifying a project with d0; use the generated repository's own Make targets for post-handoff verification.
---

# d0 workflow — THROWAWAY PROTOTYPE

Use the installed `d0` CLI as the only generation engine. The agent interviews and customizes; it does not reproduce catalog rules, prune staging files, select dependency versions, or bypass a failed gate.

## 1. Preflight

Check `d0 --version`, required local tools, an empty destination, and whether the user supplied `design.md`. Record the intended d0 release and never print secret values.

Done when the environment can run the selected workflow and any missing prerequisite is an explicit blocker.

## 2. Interview and plan

Use `d0 init` for the running release. Ask only for unresolved identity, modules, variants, locales, deployment, and optional governance choices. Keep secrets, environment overlays, dependency versions, and design prose out of `d0.yaml`.

Run `d0 plan --profile <path>`. Review the selected modules, exclusive variants, dedicated resources, pruning consequences, and required acceptance checks with the user. Resolve schema/dependency diagnostics in the profile and plan again.

Done when the plan is valid and the user approves its architectural consequences.

## 3. Generate the tested foundation

Run `d0 generate --profile <path> --destination <empty-path>` and preserve its ignored acceptance evidence. The engine validates, materializes, prunes, tests, audits, and hands off atomically.

On failure, leave the destination untouched. Read the report, correct profile or environment inputs where appropriate, and rerun. Never claim success by patching staging output or skipping a required check.

Done when the CLI reports successful handoff and the repository exists with its normalized `d0.yaml`.

## 4. Apply optional design guidance

Read the generated repository guidance and user-supplied `design.md` when present. With guidance, change code-owned tokens, component patterns, and pages without further design approval unless instructions conflict or are ambiguous. Without guidance, preserve the default and ask before changing its appearance.

Use only the selected component library and keep every concrete design value centralized. Preserve themes, localization, accessibility, CSP, hydration, and page states. These are user-owned post-generation changes; do not rerun d0 pruning or regeneration.

Done when every requested appearance change is represented in source and no unselected library or one-off styling contract has been introduced.

## 5. Initialize and verify the delivered repository

Run the applicable documented targets: `make setup`, `make up`, `make smoke`, Helm equivalents, `make check-prod`, and finally `make acceptance` after all agent modifications. Use isolated smoke resources and explicit production-like configuration. Missing checks may skip only for pruned/inapplicable modules with recorded reasons.

On failure, classify profile/environment, generated-foundation, or post-handoff change ownership. Repair only the appropriate user-owned source or configuration, rerun targeted checks, then rerun complete acceptance. Never weaken security policy or hide a failure to obtain a green result.

Done when complete acceptance passes after the last source change.

## 6. Final handoff

Inspect tracked and ignored files. Confirm `artifacts/acceptance/`, local secrets, dependencies, and build outputs remain ignored; the acceptance report is not committed. Summarize the d0 release, retained architecture, design changes, commands, evidence location, warnings, and user-owned operational/legal responsibilities.

Done when the user receives the tested repository and an accurate account of evidence and limitations, with no claim of automatic upgrades, HA, disaster recovery, or legal compliance.
