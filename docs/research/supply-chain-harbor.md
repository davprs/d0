# Research: CI supply-chain scanning, SBOMs, and Harbor publishing

- **Issue:** [davprs/d0#5](https://github.com/davprs/d0/issues/5)
- **Research date:** 2026-12-02
- **Scope:** Equivalent GitHub Actions and GitLab CI practices for building generated-project images, exercising supported configurations, scanning with Trivy, producing SBOMs, and publishing to Harbor only from protected release refs.
- **Non-goals:** Selecting d0's release policy, writing its workflows, or choosing a concrete SBOM/publishing implementation.

## How to read this report

Statements marked **Documented fact** come from the linked first-party documentation. Statements marked **Derived implication** or **Option** are consequences or design alternatives inferred from those facts, not vendor claims or decisions for d0. **Open question** identifies information that requires a d0 policy choice or verification against the actual runners and Harbor installation.

GitHub, GitLab, Docker, and Trivy links below resolve to their current documentation as accessed on the research date. Harbor claims are pinned to **Harbor 2.16.0** documentation. Current documentation can change; implementation should recheck the versions actually deployed.

## Executive summary

1. **The two CI systems can express the same controls, but their failure defaults differ.** GitHub matrices support `include`/`exclude`, default to `fail-fast: true`, and can mark individual jobs `continue-on-error`; GitLab `parallel:matrix` supports explicit variable combinations, and `allow_failure: true` lets later stages run and can leave the pipeline successful. A publishing dependency is not a security gate if an upstream scan is allowed to fail. [[GH workflow syntax]](#gh-workflow) [[GL YAML]](#gl-yaml)
2. **Protected-ref publication should be defense in depth, not one branch-name check.** Use an explicit push/ref allowlist, the platform's protected-ref signal, protected deployment credentials, and a job that depends on every required build/test/scan result. GitHub environment deployment rules can restrict branches and tags and withhold environment secrets until protection rules pass. GitLab protected variables are available only to protected branch/tag pipelines, subject to merge-request access settings. [[GH environments]](#gh-environments) [[GH contexts]](#gh-contexts) [[GL variables]](#gl-variables)
3. **Trivy does not fail on detected issues by default.** `--exit-code 1` is needed for a blocking finding policy; report generation should be separated conceptually from enforcement. The official GitLab example generates reports with `--exit-code 0`, adds a critical-vulnerability command with `--exit-code 1`, but also sets `allow_failure: true`; copying the whole example would not enforce a release gate. [[Trivy exit behavior]](#trivy-exit) [[Trivy GitLab]](#trivy-gitlab)
4. **An SBOM file, a BuildKit SBOM attestation, and a Harbor SBOM accessory are different deliverables.** Trivy can emit CycloneDX or SPDX files; BuildKit attaches SPDX in-toto attestations to image indexes; Harbor 2.16 can generate an SPDX SBOM accessory using the project's assigned scanner after new artifacts are pushed. They should not be treated as interchangeable or assumed to have identical scope. [[Trivy SBOM]](#trivy-sbom) [[Docker SBOM]](#docker-sbom) [[Harbor SBOM]](#harbor-sbom)
5. **Harbor immutability and retention operate at artifact/tag granularity with important edge cases.** Immutable-tag rules use OR logic and prevent overwriting/deletion of matching artifacts, but other tags on the same digest can remain mutable. Retention rules select what to keep, combine with OR logic, and preserve an entire artifact and all its tags if any tag is retained. Dry-run retention before execution; Harbor says a completed retention run cannot be reverted. [[Harbor immutability]](#harbor-immutability) [[Harbor retention]](#harbor-retention)
6. **A publishing robot should not also administer destructive registry policy.** Harbor project robots support OCI clients and API calls, have configurable names/expiry, and require Pull Repository together with Push Repository. Harbor's permission reference warns that tag-retention management can indirectly delete artifacts even without Delete Artifact permission. Separate publishing credentials from policy-management credentials. [[Harbor project robots]](#harbor-project-robots) [[Harbor system robots]](#harbor-system-robots)

## 1. Workflow shape and supported-configuration matrices

### Documented facts

- GitHub `jobs.<job_id>.strategy.matrix` creates job runs from variable combinations. `include` can add combinations or values, `exclude` can remove combinations, and a matrix can generate at most 256 jobs per workflow run. `max-parallel` can limit concurrency. [[GH workflow syntax]](#gh-workflow)
- GitHub matrix `fail-fast` defaults to `true`: one non-allowed matrix failure cancels all in-progress and queued jobs in that matrix. A job with `continue-on-error: true` does not trigger that cancellation for its own failure. [[GH workflow syntax]](#gh-workflow)
- GitLab `parallel:matrix` runs a job once for each specified variable combination. Multiple matrix entries can describe non-Cartesian combinations, and the number of permutations cannot exceed 200. [[GL YAML]](#gl-yaml)
- GitLab jobs in the same stage run in parallel; later stages start after the previous stage completes successfully. On an ordinary failure, later stages do not start, while other jobs already running in the current stage continue. `needs` can express dependencies independently of simple stage ordering. [[GL YAML]](#gl-yaml)
- GitLab `allow_failure: true` permits subsequent jobs to run. When the remaining jobs succeed, the pipeline is successful and the commit is marked passed; the allowed failure appears as a warning. The default is false for ordinary non-manual jobs. [[GL YAML]](#gl-yaml)
- Both platforms persist CI files separately from registry contents: GitHub uses `upload-artifact`/`download-artifact`, including `retention-days`; GitLab uses `artifacts`, including `artifacts:paths`, `artifacts:reports`, `artifacts:when`, and `artifacts:expire_in`. [[GH artifacts]](#gh-artifacts) [[GL YAML]](#gl-yaml)

### Derived implications and options

- Model the **supported configuration set explicitly**, rather than assuming a full Cartesian product. A useful logical matrix dimension set is: project recipe/framework, language/runtime version, package manager, base-image variant, and target platform. Use GitHub `include`/`exclude` or separate GitLab matrix entries to include exactly the supported combinations and representative smoke coverage for each.
- Give every matrix leg a stable identifier and unique report/SBOM artifact names. Otherwise parallel legs can overwrite generic files such as `trivy.json` or `sbom.json` and make release evidence ambiguous.
- A logical release pipeline should have these ordered gates, even if some work is parallelized:

  1. Resolve the supported configuration and platform set.
  2. Build and test each required configuration.
  3. Scan each required image/platform and generate the selected SBOM evidence.
  4. Aggregate all required results into one blocking release gate.
  5. Only for an allowed protected release ref, authenticate and publish.
  6. Record the digest actually pushed and verify its associated metadata/SBOM representation.

  GitHub `needs` and GitLab `needs`/stage dependencies can enforce this order. The aggregate must require every supported leg, not merely whichever leg happens to finish last.
- Decide matrix failure semantics deliberately. `fail-fast: false` preserves evidence from other legs after a failure; the default `true` reduces wasted work but can cancel useful diagnostics. Neither choice should convert a failure into success.
- Do not put `continue-on-error: true` or `allow_failure: true` on a scan/test leg that is required for publication. If informational scanning is also desired, make it a visibly separate job and ensure no publishing dependency mistakes it for the blocking scan.
- Preserve machine-readable scan/SBOM outputs on both success and failure where useful for diagnosis, while leaving the enforcement command's nonzero result intact. This is distinct from allowing the job to pass.

## 2. Building and scanning the same artifact

### Documented facts

- Buildx `--platform` builds one or more target OS/architecture variants. Multi-platform output is an image index containing platform-specific manifests. With the `docker-container` driver, results are not automatically loaded into the local Docker Engine image store and can be pushed directly to a registry. [[Docker multi-platform]](#docker-multi-platform)
- Trivy can scan images from Docker Engine, containerd, Podman, a Docker Registry HTTP API V2/OCI Distribution registry, image tar files, or OCI-layout directories. `--platform=os/architecture` selects a platform. [[Trivy images]](#trivy-images)
- BuildKit's local exporter can write an SBOM attestation as `sbom.spdx.json` for validation before push. Docker recommends validating generated SBOMs before pushing. [[Docker SBOM]](#docker-sbom)

### Derived implications and options

- **Scan what is published, identified by digest.** A tag-only scan can be ambiguous when tags move. Record the source revision, configuration identifier, platform, scanner version/database metadata, image digest, and SBOM subject digest in the retained evidence.
- **Single-platform option:** build/export once, test and scan that local artifact, then push the same artifact after all gates pass. This most directly enforces “no publication before scan.”
- **Multi-platform option:** build/export every required platform artifact, test and scan each with the appropriate platform, then assemble/push the release index only after all legs pass. Avoid assuming that scanning only the runner's default `linux/amd64` variant covers every architecture.
- **Push-then-scan alternative:** pushing by digest to a restricted release repository before scanning simplifies remote multi-platform scanning, but a failing artifact has already been published. It also interacts badly with immutable tags if a corrected rebuild reuses the tag. This alternative requires an explicit d0 definition of whether a pre-scan registry artifact counts as “published,” plus a quarantine/cleanup policy; this report does not choose it.
- Do not rebuild independently for test and release and assume the two tags represent identical content. Pass the tested artifact or its digest through the release process, then verify the post-push digest.

## 3. Trivy scanning and release enforcement

### Documented facts

- For files inside container images, Trivy enables vulnerability and secret scanning by default. Misconfiguration and license scanning are configurable with `--scanners`. Image **configuration** misconfiguration and secret scanning are disabled by default and require `--image-config-scanners`. [[Trivy images]](#trivy-images)
- Trivy exits with code 0 by default even when security issues are found. `--exit-code` selects a nonzero result when matching issues are found. `--severity` filters findings, and `--exit-on-eol` can independently fail for an end-of-life OS. [[Trivy exit behavior]](#trivy-exit)
- `--ignore-unfixed` is shorthand for ignoring the documented unfixed statuses, leaving fixed vulnerabilities. Ignore files can suppress finding IDs; `.trivyignore` supports `exp:YYYY-MM-DD`, and the experimental YAML ignore format supports `expired_at`, paths, package URLs, and statements. [[Trivy filtering]](#trivy-filtering)
- Trivy's official GitLab examples distinguish report generation (`--exit-code 0`), console reporting, and critical-vulnerability enforcement (`--exit-code 1`). One example sets `allow_failure: true`; another leaves the job blocking and stores the report with `artifacts:when: always`. [[Trivy GitLab]](#trivy-gitlab)
- Trivy documentation points GitHub users to the official `aquasecurity/trivy-action`; direct CLI/container execution is also possible. [[Trivy GitHub]](#trivy-github)

### Derived implications and options

- Treat these as separate policy inputs, not defaults to copy silently:
  - scanners: vulnerabilities, secrets, image-config checks, misconfiguration, licenses;
  - severities that block versus those only reported;
  - whether unfixed findings block;
  - whether an EOL base OS blocks;
  - exception identifiers, rationale, owner, scope, and expiry;
  - behavior when vulnerability databases or the target registry cannot be reached.
- A robust gate fails on **both detected policy violations and scanner/infrastructure errors**. A report command with `--exit-code 0` must not be the only scan result consumed by the release job.
- Keep a full informational report if desired, then run a narrowly defined blocking policy. For example, the *shape* can be “write all findings without failing; fail on the selected severity/status set,” rather than hard-coding critical-only as a d0 decision.
- Do not infer vulnerability coverage from SBOM generation. As documented below, CycloneDX output alone disables Trivy security scanning unless vulnerability scanning is explicitly requested.
- Version and integrity-pin the Trivy binary/container/action and any CI actions/includes. The official GitLab example dynamically downloads the latest Trivy release for illustration; reproducing that behavior would make scanner results and supply-chain trust change without a repository change.
- Cache Trivy data only within the chosen freshness and availability policy. A stale cache and an unavailable database are different failure modes; neither should silently produce an empty report.

## 4. SBOM mechanisms and scope

### Documented facts

#### Standalone Trivy SBOMs

- Trivy can generate CycloneDX, SPDX tag-value, and SPDX JSON through `--format` on targets such as `image`, `fs`, and `rootfs`. It can scan an SBOM as input with `trivy sbom`. [[Trivy SBOM]](#trivy-sbom)
- CycloneDX output can represent an SBOM or a Bill of Vulnerabilities. By default `--format cyclonedx` represents an SBOM, disables security scanning, and does not include vulnerabilities; `--scanners vuln` explicitly enables vulnerability scanning and inclusion in the CycloneDX report. [[Trivy SBOM]](#trivy-sbom)

#### BuildKit SBOM attestations

- `docker buildx build --sbom=true` (shorthand for `--attest type=sbom`) creates a JSON-encoded SPDX document in an in-toto predicate and attaches it to the final image. The default generator is the BuildKit Syft scanner plugin, not Trivy. [[Docker SBOM]](#docker-sbom)
- By default BuildKit scans only the final stage. `ARG BUILDKIT_SBOM_SCAN_CONTEXT=true` and `ARG BUILDKIT_SBOM_SCAN_STAGE=...` can include build context and additional built stages. Passing the corresponding CLI `--build-arg` without declaring the Dockerfile `ARG` has no effect. [[Docker SBOM]](#docker-sbom)
- BuildKit stores attestations as manifest objects in the image index. Attestation manifests reference their subject manifest and use `unknown/unknown` platform descriptors so runtimes do not execute them. Platform-specific SBOM data can be inspected for multi-platform images. [[Docker attestation storage]](#docker-attestation-storage) [[Docker SBOM]](#docker-sbom)

#### Harbor-generated SBOM accessories

- Since Harbor 2.11, Harbor supports automatic SBOM generation with its default Trivy scanner. In Harbor 2.16, enabling project SBOM generation causes **newly pushed artifacts** to trigger generation using the scanner assigned in the project's Scanner section. Manual generation is also available. [[Harbor SBOM]](#harbor-sbom)
- Harbor's UI exposes package name/version/license and an SPDX download for the generated SBOM. The SBOM is an accessory of the subject artifact. [[Harbor SBOM]](#harbor-sbom)
- Deleting an SBOM accessory removes it from the artifact/UI, while final physical deletion occurs during garbage collection. It can also be deleted with its subject. Harbor supports push- and pull-based replication of artifacts with their corresponding SBOMs. [[Harbor SBOM]](#harbor-sbom)

### Derived implications and options

These mechanisms answer different questions:

| Mechanism | Producer and timing | Typical form/location | Scope implication |
| --- | --- | --- | --- |
| Trivy standalone | CI, from an image/filesystem/rootfs | CycloneDX or SPDX file; optionally retained as a CI artifact | Depends on the Trivy target and scanner detection logic |
| BuildKit attestation | BuildKit during image build; Syft plugin by default | SPDX in-toto attestation stored with the OCI image index | Final stage by default; can explicitly include context/build stages |
| Harbor SBOM accessory | Harbor's assigned scanner after push or on manual request | Harbor-managed SPDX SBOM accessory | Registry-side inventory for the selected pushed artifact |

- Select the required consumer and trust boundary before selecting a mechanism: developer download, release evidence, registry UI, replication, attestation verification, or vulnerability rescanning have different needs.
- Enabling more than one mechanism may be useful, but outputs can differ in producer, package coverage, timestamps, and subject identity. Do not describe them as duplicate proof of exactly the same inventory without comparing them.
- A standalone SBOM file uploaded as a CI artifact is **not automatically** an OCI attestation or a Harbor SBOM accessory. Conversely, a BuildKit attestation is not documented here as automatically becoming Harbor's UI-generated SBOM accessory.
- For BuildKit, explicitly decide whether build-time dependencies and generated source context belong in the inventory. Final-stage-only SBOMs can omit software used to produce the shipped artifact.
- Associate every SBOM with the immutable image digest and platform where applicable. A tag alone is insufficient when mutable tags exist.
- Validate SBOM parseability, format/version, nonempty package coverage, and subject digest before treating SBOM generation as successful. These checks complement, rather than replace, vulnerability scanning.

## 5. Protected release refs and credentials

### Documented facts

#### GitHub Actions

- `github.ref_protected` is a boolean that is true when branch protections or rulesets are configured for the triggering ref. `github.ref_type` distinguishes `branch` and `tag`; `github.ref` is the fully formed ref. [[GH contexts]](#gh-contexts)
- Rulesets control interactions with branches and tags and can have configured bypass actors. [[GH rulesets]](#gh-rulesets)
- A job referencing a GitHub environment must satisfy that environment's deployment protection rules before running or accessing environment secrets. Deployment rules can allow selected branches and tags, with branch and tag patterns configured individually. Environment secrets are available only to jobs using the environment and only after applicable rules pass. [[GH environments]](#gh-environments)
- GitHub OIDC lets a workflow request a short-lived token for a trusting external service instead of duplicating long-lived cloud credentials. The external service must establish and constrain that trust. [[GH OIDC]](#gh-oidc)
- GitHub recommends least-privilege credentials and `GITHUB_TOKEN` permissions, and cautions that secret redaction is not guaranteed for every transformation. [[GH secure use]](#gh-secure-use)

#### GitLab CI

- `CI_COMMIT_REF_PROTECTED` is `true` when the pipeline runs on a protected branch or tag. Protected branches and protected tags are configured separately. [[GL predefined variables]](#gl-predefined) [[GL protected branches]](#gl-protected-branches) [[GL protected tags]](#gl-protected-tags)
- A protected CI/CD variable is available only to pipelines on protected branches/tags. Merge-request and merged-results pipelines can optionally be granted access to protected variables/runners. [[GL variables]](#gl-variables)
- Fork pipelines do not receive parent-project CI/CD variables by default, but running a fork merge-request pipeline in the parent project makes all variables available. GitLab explicitly warns that malicious pipelines can compromise both masked and protected variables and that masking is not a guarantee against malicious access. [[GL variables]](#gl-variables)
- GitLab `id_tokens` issues OIDC JWTs for third-party authentication. Tokens contain claims including project/ref identity and `ref_protected`; the relying service validates audience and trust claims. [[GL OIDC]](#gl-oidc)

### Derived implications and options

Use independent, mutually reinforcing publication conditions:

1. **Event/ref allowlist:** run the publish job only for the intended push event and explicit protected branch/tag patterns; do not let a merge-request event publish merely because its target branch is protected.
2. **Protected-ref assertion:** additionally require `github.ref_protected` in GitHub or `CI_COMMIT_REF_PROTECTED == "true"` in GitLab. This checks platform configuration, not a naming convention alone.
3. **Credential boundary:** in GitHub, place Harbor credentials in an environment restricted to the same selected refs, optionally with required reviewers. In GitLab, mark Harbor variables protected and review protected-variable access for merge-request pipelines and protected environments/runners.
4. **Dependency gate:** require all supported tests/scans to succeed before the credentialed publish job starts.
5. **Least privilege:** use a project-scoped Harbor robot with only the repository operations needed by that job; do not reuse a personal account or a registry-policy administration robot.

A branch/tag rule controls who can change a ref; it does not by itself prove that the workflow is safe. Conversely, a workflow `if` condition does not protect a secret stored in an insufficiently restricted credential store. Both layers are needed.

OIDC is an **option only when a relying party is configured to trust the CI issuer and map constrained claims to least-privilege access**, for example a secrets broker or supported credential-exchange service. The CI OIDC documents do not by themselves establish an end-to-end Harbor login flow. Do not assume that a GitHub/GitLab JWT can replace a Harbor robot secret without verifying the actual Harbor and broker capabilities.

Avoid printing credentials, passing them through untrusted scripts, or making them available to build/test jobs that do not need them. Rotation and revocation procedures must include the CI copy and the Harbor robot, especially because Harbor cannot recover an original robot secret.

## 6. Harbor robot accounts and API considerations

### Documented facts

- A Harbor project robot authenticates with a secret for OCI-client or Harbor API automation and cannot log in to the Harbor UI. Its name follows `<prefix><project_name>+<account_name>`; the administrator controls the shared prefix. [[Harbor project robots]](#harbor-project-robots)
- Project robots can have an expiration or be configured never to expire. Harbor does not retain recoverable robot secret tokens after creation; the creator must export/copy the secret, and can later refresh it. [[Harbor project robots]](#harbor-project-robots)
- Push Repository permission must be assigned together with Pull Repository. [[Harbor project robots]](#harbor-project-robots)
- System robots can span multiple projects and use `<prefix><account_name>`. Harbor documents a default expiry of 30 days unless the system setting is changed, and a default `robot$` prefix unless configured otherwise. [[Harbor system robots]](#harbor-system-robots)
- Harbor's permission reference includes endpoints for robot, immutable-tag, tag-retention, artifact, accessory, scan, and scanner operations. It warns that tag-retention create/update/delete/operate permissions can indirectly purge artifacts even when Delete Artifact is absent. [[Harbor system robots]](#harbor-system-robots)
- Harbor 2.16 exposes Swagger UI at `https://<harbor_ip>/devcenter-api-2.0`, using basic authentication for API explorer calls. [[Harbor API]](#harbor-api)

### Derived implications and options

- Prefer a separate project robot per trust boundary rather than a system robot spanning all projects. A publisher normally needs Pull Repository + Push Repository, not robot administration, immutable-tag administration, retention operation, project membership, or scanner administration.
- If CI provisions robots or retention/immutability rules through the API, use a **separate, more privileged provisioning identity** and a separate approval path. Do not grant those permissions to every image publisher merely because the same API supports them.
- Store the full generated robot username exactly; do not hard-code an assumed `robot$` prefix. Model expiration and secret refresh in operational runbooks so rotation does not unexpectedly break releases.
- Use the target instance's Swagger document as the request/response authority when implementing API automation. The documentation confirms the API surface, not that every operation is safe to retry blindly; create/refresh/retention operations need explicit idempotency and failure handling.
- No Harbor instance was available for this research. Exact API payloads, asynchronous scan/SBOM completion behavior, and retry responses remain verification tasks rather than tested findings.

## 7. Immutable tags, digests, and publication retries

### Documented facts

- Harbor normally permits re-pushing a tag so it moves to another artifact, leaving the prior artifact tagless. The SHA-256 digest remains a reliable identifier. [[Harbor immutability]](#harbor-immutability)
- Project tag-immutability rules prevent an artifact with an existing matching tag from being overwritten, deleted, re-tagged, or altered through replication. Multiple rules use OR logic; a project can have up to 15 rules. [[Harbor immutability]](#harbor-immutability)
- If one tag on an artifact is immutable, that artifact cannot be deleted, but another tag pointing to the same digest can still be deleted unless it is also protected. [[Harbor immutability]](#harbor-immutability)

### Derived implications and options

- Release tags intended as permanent version identifiers should match an immutability rule, while deliberately movable channels need a separately understood policy. A movable alias and an immutable version tag on one digest do **not** receive identical tag-level mutability.
- Publish and verify by digest. Record the digest returned by the actual push and bind SBOM/scan evidence to it.
- CI retries must not interpret every existing-tag response as permission to overwrite. Before retrying, determine whether the existing tag names the intended digest, a prior partial push, or a conflicting release. Test the actual Harbor version's response to re-pushing identical content under an immutable rule.
- Do not “fix” a failed release by replacing an immutable version tag. A corrected artifact needs the project's chosen new-version/recovery process; the research does not define that process.

## 8. Retention: CI evidence versus Harbor artifacts

### Documented facts

#### CI artifacts

- GitHub `retention-days` customizes an uploaded artifact's lifetime and cannot exceed the repository/organization/enterprise limit. [[GH artifacts]](#gh-artifacts)
- GitLab `artifacts:expire_in` controls artifact expiry. It does not expire artifacts from the latest successful job unless the project/instance option to keep latest artifacts is disabled. Too-short expiry can make a later job fail when retrieving a needed artifact. [[GL YAML]](#gl-yaml)

#### Harbor tag retention

- Harbor retention rules identify tags/artifacts to **retain**; unmatched items are discarded. Rules can select by repository, artifact count or age (push/pull based), and tag pattern, with an option concerning untagged artifacts. [[Harbor retention]](#harbor-retention)
- Multiple rules use OR logic, run concurrently, and have no priority. A project can have up to 15 retention rules. `retain always` is available. [[Harbor retention]](#harbor-retention)
- Retention matching occurs at tag level, but retention/deletion occurs at artifact level: if one tag on a multi-tag artifact is retained, the whole artifact and all its tags are retained. [[Harbor retention]](#harbor-retention)
- Rules can be scheduled, dry-run, or run immediately. Harbor warns that a rule run cannot be reverted and strongly recommends a dry run. Retention cannot bypass project quotas. [[Harbor retention]](#harbor-retention)
- Harbor notes that vulnerability scanning can update an image's last pull time, affecting retention rules based on pull time. [[Harbor global settings]](#harbor-global)

### Derived implications and options

- Maintain separate retention policies for:
  1. short-lived CI reports and diagnostic artifacts;
  2. long-term release SBOM/scan evidence;
  3. Harbor release artifacts;
  4. Harbor temporary/non-release artifacts and untagged content.

  A GitHub/GitLab artifact expiry does not delete a Harbor image, and Harbor retention does not preserve CI evidence.
- Account for OR semantics and shared digests before estimating deletion. A narrow release-retention rule can preserve additional mutable aliases on the same artifact; a broad second rule can preserve far more than the first rule alone.
- If release artifacts must persist, explicitly include their repository/tag set in an always-retained or otherwise sufficient rule and dry-run the complete combined policy. Do not rely on rule ordering that Harbor does not provide.
- Prefer push-time/count criteria only after assessing their meaning; pull-time retention can be influenced by scanner activity as well as consumers.
- Clarify how the actual Harbor version applies retention to immutable artifacts and to SBOM accessories/attestations before enabling scheduled deletion. The cited retention page does not fully specify those interactions, while the SBOM page documents garbage collection only for accessory deletion.
- Keep registry-policy modification and retention execution out of the ordinary publishing robot's permission set, particularly because a retention run is irreversible.

## 9. Failure behavior checklist for equivalent workflows

| Failure or condition | Documented platform behavior | Derived release requirement |
| --- | --- | --- |
| One GitHub matrix leg fails | Default `fail-fast: true` cancels in-progress/queued matrix jobs. | Publishing must remain unreachable; choose fail-fast only as a diagnostics/cost tradeoff. |
| GitHub job has `continue-on-error: true` | Its failure need not fail the workflow or cancel siblings. | Never use it on required test/scan/publish prerequisites. |
| One ordinary GitLab stage job fails | Later stages do not start; current-stage jobs continue. | Put publication after all required gates or use equivalent blocking `needs`. |
| GitLab job has `allow_failure: true` | Later jobs can run and pipeline/commit can be successful. | Never use it on the blocking scan gate. |
| Trivy finds vulnerabilities without `--exit-code` | Trivy exits 0 by default. | Add a deliberate nonzero enforcement result. |
| Report generation succeeds but enforcement fails | Reports can still be uploaded on failure/always. | Preserve evidence without converting the job to success. |
| Ref name matches but ref is not protected | A name-only condition can pass. | Require the protected-ref signal and protected credentials too. |
| Protected ref runs untrusted pipeline changes | Masking/protection does not stop malicious code from exfiltrating accessible secrets. | Review CI changes; restrict fork/MR access and credentialed runners. |
| Push conflicts with immutable tag | Harbor rejects alteration/overwrite of the protected artifact/tag. | Fail visibly and resolve by digest/version policy; never silently move the tag. |
| Registry/API call is interrupted | Documentation does not make arbitrary mutations idempotent. | Reconcile actual remote state before retrying; distinguish partial success. |
| Retention rule matches too broadly | OR rules preserve union; deletion is artifact-level and irreversible after run. | Dry-run the complete policy and restrict operational permissions. |

## 10. Open questions for d0 and the target environment

These are intentionally unresolved rather than implicit product decisions:

1. **Release refs:** Which protected branches and/or tag patterns are release refs? Are annotated/signed tags required, and who may create them or bypass rules?
2. **Supported matrix:** Which generated-project recipes, runtimes, package managers, base-image variants, and platforms are mandatory release gates versus informational coverage?
3. **Multi-platform flow:** Must d0 scan every platform before any Harbor push, or is a restricted push-then-scan/quarantine flow acceptable? Which builder/export mechanism preserves the exact tested artifacts?
4. **Vulnerability policy:** Which scanners, severities, fix statuses, secret/image-config checks, and EOL conditions block? What database freshness, offline behavior, and exception approval/expiry policy applies?
5. **SBOM contract:** Do consumers need CycloneDX, SPDX files, BuildKit attestations, Harbor accessories, or a combination? Must build-time stages/context be inventoried? What subject-digest and platform validation is required?
6. **Harbor compatibility:** What Harbor/Trivy/BuildKit versions are deployed? Does the target project use Trivy as its assigned scanner, and how does it display or retain externally attached attestations alongside Harbor-generated accessories?
7. **Credential exchange:** Is a project robot secret the available mechanism, or is there a trusted OIDC secrets/credential broker? What robot expiry, rotation, revocation, and runner trust boundaries apply?
8. **Tag model:** Which tags are immutable version tags versus movable aliases? How should CI reconcile an existing tag/digest on retry, and what is the recovery process for a failed release?
9. **Retention:** How long should CI diagnostics and release evidence persist? Which Harbor tags/untagged artifacts are retained, and what dry-run evidence validates accessory and immutable-artifact behavior?
10. **API automation:** Does d0 need API management of robots, scanners, SBOM generation, immutability, or retention at all? If so, which separate identity owns those operations, and what asynchronous status/retry behavior does the target instance exhibit?

## Sources

All sources are first-party documentation accessed on **2026-12-02**.

<a id="gh-workflow"></a>
1. **GitHub Actions — Workflow syntax:** matrix, `fail-fast`, `continue-on-error`, `max-parallel`, and job dependencies. <https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idstrategymatrix>

<a id="gh-contexts"></a>
2. **GitHub Actions — Contexts reference:** `github.ref`, `github.ref_type`, and `github.ref_protected`. <https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#github-context>

<a id="gh-environments"></a>
3. **GitHub Actions — Managing environments for deployment:** deployment branch/tag rules and environment secret availability. <https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments>

<a id="gh-rulesets"></a>
4. **GitHub — About rulesets:** branch/tag interactions and bypass actors. <https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets>

<a id="gh-oidc"></a>
5. **GitHub Actions — OpenID Connect:** short-lived external-service credentials and trust. <https://docs.github.com/en/actions/concepts/security/openid-connect>

<a id="gh-secure-use"></a>
6. **GitHub Actions — Secure use reference:** least privilege and secret-handling caveats. <https://docs.github.com/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions>

<a id="gh-artifacts"></a>
7. **GitHub Actions — Store and share data with workflow artifacts:** artifact transfer and `retention-days`. <https://docs.github.com/en/actions/how-tos/writing-workflows/choosing-what-your-workflow-does/storing-and-sharing-data-from-a-workflow>

<a id="gl-yaml"></a>
8. **GitLab — CI/CD YAML syntax reference:** `parallel:matrix`, stages, `needs`, `allow_failure`, and artifacts including `expire_in`. <https://docs.gitlab.com/ci/yaml/#parallelmatrix>

<a id="gl-variables"></a>
9. **GitLab — CI/CD variables:** protected/masked variables, fork behavior, and malicious-pipeline risk. <https://docs.gitlab.com/ci/variables/#cicd-variable-security>

<a id="gl-predefined"></a>
10. **GitLab — Predefined CI/CD variables:** `CI_COMMIT_REF_PROTECTED`. <https://docs.gitlab.com/ci/variables/predefined_variables/>

<a id="gl-protected-branches"></a>
11. **GitLab — Protected branches.** <https://docs.gitlab.com/user/project/repository/branches/protected/>

<a id="gl-protected-tags"></a>
12. **GitLab — Protected tags.** <https://docs.gitlab.com/user/project/protected_tags/>

<a id="gl-oidc"></a>
13. **GitLab — OIDC authentication using ID tokens:** `id_tokens`, audiences, and ref/project claims. <https://docs.gitlab.com/ci/secrets/id_token_authentication/>

<a id="trivy-images"></a>
14. **Trivy — Container Image:** scan targets, defaults, image-config scanners, registries, OCI/tar inputs, and platform selection. <https://trivy.dev/latest/docs/target/container_image/>

<a id="trivy-exit"></a>
15. **Trivy — Other configuration:** scanner selection, exit codes, and `--exit-on-eol`. <https://trivy.dev/latest/docs/configuration/others/>

<a id="trivy-filtering"></a>
16. **Trivy — Filtering:** severity, fix status, `--ignore-unfixed`, and ignore expiry/scope. <https://trivy.dev/latest/docs/configuration/filtering/>

<a id="trivy-sbom"></a>
17. **Trivy — SBOM:** CycloneDX/SPDX generation, SBOM scanning, and CycloneDX security-scanning behavior. <https://trivy.dev/latest/docs/supply-chain/sbom/>

<a id="trivy-gitlab"></a>
18. **Trivy — GitLab CI integration:** reporting/enforcement commands, `allow_failure`, and artifact examples. <https://trivy.dev/docs/latest/tutorials/integrations/gitlab-ci/>

<a id="trivy-github"></a>
19. **Trivy — GitHub Actions integration:** official action pointer. <https://trivy.dev/docs/latest/tutorials/integrations/github-actions/>

<a id="docker-multi-platform"></a>
20. **Docker — Multi-platform builds:** image indexes, builders, local-store behavior, and `--platform`. <https://docs.docker.com/build/building/multi-platform/>

<a id="docker-sbom"></a>
21. **Docker — SBOM attestations:** BuildKit SPDX/in-toto generation, validation, scan scope, generator, and inspection. <https://docs.docker.com/build/metadata/attestations/sbom/>

<a id="docker-attestation-storage"></a>
22. **Docker — Image attestation storage:** OCI manifests, subject references, and `unknown/unknown` descriptors. <https://docs.docker.com/build/metadata/attestations/attestation-storage/>

<a id="harbor-project-robots"></a>
23. **Harbor 2.16 — Create Project Robot Accounts:** naming, authentication, permissions, expiry, and secret refresh. <https://goharbor.io/docs/2.16.0/working-with-projects/project-configuration/create-robot-accounts/>

<a id="harbor-system-robots"></a>
24. **Harbor 2.16 — Create System Robot Accounts:** system scope, defaults, and permission/API reference including retention risk. <https://goharbor.io/docs/2.16.0/administration/robot-accounts/>

<a id="harbor-api"></a>
25. **Harbor 2.16 — View the Harbor REST API:** Swagger UI location and basic authentication. <https://goharbor.io/docs/2.16.0/working-with-projects/using-api-explorer/>

<a id="harbor-immutability"></a>
26. **Harbor 2.16 — Tag Immutability Rules:** OR logic, overwrite/deletion behavior, digests, and multi-tag behavior. <https://goharbor.io/docs/2.16.0/working-with-projects/working-with-images/create-tag-immutability-rules/>

<a id="harbor-retention"></a>
27. **Harbor 2.16 — Create Tag Retention Rules:** retain semantics, filters, OR logic, shared-digest behavior, dry runs, and irreversibility. <https://goharbor.io/docs/2.16.0/working-with-projects/working-with-images/create-tag-retention-rules/>

<a id="harbor-sbom"></a>
28. **Harbor 2.16 — SBOM Generation Capabilities:** automatic/manual SPDX accessories, deletion/garbage collection, and replication. <https://goharbor.io/docs/2.16.0/administration/sbom-integration/>

<a id="harbor-global"></a>
29. **Harbor 2.16 — Configure Global Settings:** scanner updates to last pull time and pull-based retention interaction. <https://goharbor.io/docs/2.16.0/administration/general-settings/>
