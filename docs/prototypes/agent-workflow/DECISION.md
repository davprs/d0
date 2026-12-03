# Decision: CLI-gated agent workflow

## Verdict

Use six ordered gates: **preflight → interview/plan → generate → optional design customization → initialize/verify → final handoff**. The workflow is viable if plan approval and acceptance are hard gates, generation remains exclusively CLI-owned and atomic, and every post-generation source change is followed by complete acceptance.

The interactive explorer confirmed three important behaviors:

- Completing an unapproved plan is rejected without advancing.
- Supplying `design.md` permits source customization, but final delivery still requires the initialize/verify gate.
- Generation failure leaves the destination untouched; recovery repeats the generation gate rather than patching staging output or skipping checks.

## Contract captured by the prototype

- The agent captures intent and operates the installed d0 CLI; it never reimplements catalog rules, selects dependency versions, prunes staging files, or bypasses a failed gate.
- `d0 plan` exposes architectural and pruning consequences for user approval before `d0 generate` creates the repository.
- The CLI performs deterministic materialization, pruning, local validation/testing, production auditing, and atomic repository handoff.
- Optional `design.md` affects only post-generation, user-owned appearance source. It does not trigger regeneration or another pruning pass.
- The generated repository's shared Make targets verify the final source after all agent modifications. Only genuinely pruned/inapplicable checks may be skipped, with reasons recorded.
- Failure recovery preserves evidence and ownership. A generated-foundation defect must remain visible as such; security checks cannot be weakened to obtain a green result.
- Final handoff reports the exact d0 release, retained architecture, design changes, commands, ignored evidence, warnings, and operational/legal responsibilities without upgrade, HA, DR, or compliance claims.

## Validation

`index.html` is self-contained and opens directly without a server. Its pure workflow reducer was exercised for the unapproved-plan, guided-design handoff, and generation-failure/recovery paths. JavaScript syntax validation and `git diff --check` passed. The page also provides free play and guided tabs for the default, design-change, generation-failure, and unapproved-plan scenarios.

## Remaining implementation work

The production skill should reuse this order and completion criteria, while the CLI and generated-repository tickets define the actual commands and evidence formats. No additional product decision was exposed by the prototype.
