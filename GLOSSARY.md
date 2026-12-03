# d0

The shared language for d0's project-generation model and the repositories it produces.

## Language

**Project Profile**:
A user's declarative description of project identity and desired feature modules, independent of dependency versions, secrets, environment overlays, and design guidance.
_Avoid_: Lockfile, environment configuration

**Feature Module**:
A named capability or capability variant that can be selected or removed as a coherent unit.
_Avoid_: File fragment

**Infrastructure Resource**:
A runtime service or datastore whose ownership and dependencies are tracked independently of user-facing features and is dedicated to a concern by default.

**Module Pack**:
The declarative, d0-release-owned implementation of a Feature Module, including its rules, artifacts, templates, and verification contributions.
_Avoid_: Generator subclass, agent instruction set

**Supported Configuration**:
A set of selected feature modules that satisfies all declared dependency rules.

**Pruning**:
The one-way removal of unselected features and their unused artifacts before a generated project is validated and handed off.
_Avoid_: Upgrade, migration

**Generated Project**:
The validated, user-owned repository produced from a Project Profile.
_Avoid_: Managed template instance

**Design Guidance**:
Optional user-owned design intent interpreted by a coding agent when building or changing the generated project's appearance.
_Avoid_: Generator configuration, validated design schema

**Default Design**:
The built-in appearance used when no Design Guidance is supplied.

**Principal**:
The typed authenticated identity and explicitly scoped authority derived from validated token claims, distinguishing end users from service accounts.
_Avoid_: Browser session, decoded token, role array

**Acceptance Contract**:
The module-conditional commands, behaviors, and proof a Generated Project must satisfy before handoff.

**Acceptance Report**:
An ignored local or CI artifact recording the checks executed against a Generated Project and their results.
_Avoid_: Tracked generation state

**Environment Overlay**:
Environment-specific values and secret-delivery choices applied to a Generated Project independently of its selected feature modules.
_Avoid_: Project Profile, feature selection

**Handoff**:
The boundary at which a validated Generated Project becomes user-owned and subsequent changes fall outside d0's compatibility guarantee.
_Avoid_: Regeneration, managed update

**Stable Release**:
An immutable d0 version whose complete bundled catalog and every Supported Configuration have passed the required release evidence.
_Avoid_: Latest, experimental catalog

**Storage Provider Variant**:
A choice between bundled SILO and an external S3-compatible endpoint behind the same application storage capability.
_Avoid_: User-selected storage dependency version

**Backup Contract**:
The scheduled protected copies and restore-verification expectations for retained stateful resources, distinct from persistence, high availability, or disaster recovery.
_Avoid_: Volume persistence, replication guarantee

**Operational Telemetry**:
Bounded, nonsensitive service measurements and their conditional Prometheus/Grafana visualization, distinct from visitor behavior collection.
_Avoid_: Product analytics, arbitrary user-labelled metrics

**Product Analytics**:
Consent-gated visitor measurement backed by the optional Matomo module, distinct from infrastructure health and performance telemetry.
_Avoid_: Operational telemetry, tracking enabled by default

**Expected Matrix**:
The release-owned manifest of every canonical Supported Configuration and its required acceptance contributions.
_Avoid_: Representative sample, pairwise matrix
