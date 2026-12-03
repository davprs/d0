# Research: non-stopping PGSTY SILO backups

- **Issue:** [davprs/d0#13](https://github.com/davprs/d0/issues/13)
- **Research date:** 2026-12-03
- **Scope:** reassess the cold-SILO volume-backup preference in the deployment prototype; compare native replication and export features, paused replicas, live storage snapshots, and S3 API collection; recommend an online operational policy for Compose and Helm.
- **Non-scope:** production implementation, deployment of a test cluster, changes to the ADR or prototype, a universal S3 compatibility claim, or a guaranteed recovery objective before restore testing.

## Reading conventions

**Fact** is supported by the linked primary source. **Implication** is a design inference from those facts. **Option** is a possible implementation or operating policy, not an existing d0 feature. **Unknown** requires a compatibility test, provider documentation, or a product decision. “Complete” below means every object/version admitted to a run's manifest was collected without an unresolved error; it does **not** mean that all objects existed at one instant.

SILO is PGSTY's independently maintained MinIO fork. Its documentation retains `MinIO`, `mc`, and `MINIO_*` interface names. Upstream behavior is not assumed where SILO documents different behavior.

The exact baseline reviewed was SILO Server `RELEASE.2026-11-12T00-00-00Z`, package `20261112000000.0.0`, source [`44e848fedf8cec3d8c0da4b1aa8422390a2b7a8b`](https://github.com/pgsty/silo/commit/44e848fedf8cec3d8c0da4b1aa8422390a2b7a8b), embedded Console `2.7.2`, `mcli 20261112`, `silo-pkg 3.16.1`, and Helm chart `7.0.5`. SILO documentation was reviewed at [`ccb831e9b400da1ad9e6468db76122c816b3f04d`](https://github.com/pgsty/silo.pgsty.com/commit/ccb831e9b400da1ad9e6468db76122c816b3f04d). Restic observations use `v0.20.0`, released 2026-11-19 at source commit [`9c88ff768f10c192dc6a87619a65a16374080e33`](https://github.com/restic/restic/commit/9c88ff768f10c192dc6a87619a65a16374080e33). Kubernetes group-snapshot observations use the v1.36 GA announcement dated 2026-05-08. All web sources were accessed on 2026-12-03. [SILO release notes](https://silo.pgsty.com/release/silo-20261112/) · [restic 0.20.0 release](https://github.com/restic/restic/releases/tag/v0.20.0) · [Kubernetes v1.36 group snapshots](https://kubernetes.io/blog/2026/05/08/kubernetes-v1-36-volume-group-snapshot-ga/)

## Executive recommendation

**Supersede the cold-SILO preference with an online, version-aware S3 API collector whose staging area is committed to a separate encrypted restic repository only after a complete run.** Keep bucket and IAM exports in the same protected backup set. Do not stop SILO, freeze its service, pause a replica, or snapshot a live volume as part of the portable default.

This is a sound online method only with an explicit consistency contract:

- each collected object version has its own bytes, identity, observation times, metadata, and locally computed SHA-256 digest;
- a run can mix observations made at different times and can mix object versions with bucket/IAM configuration from another time;
- there is **no cross-object, cross-bucket, SILO/PostgreSQL, or application-wide atomic recovery point**;
- an unreadable, ambiguous, changing, or unauthorized required object makes the run incomplete and prevents a successful restic snapshot from being published;
- a successful run is not a verified recovery point until an isolated restore drill has passed.

This removes the availability cost of cold backup without pretending that online collection has transactional semantics. Applications needing a coherent multi-object recovery point must provide their own consistency boundary or accept per-object recovery; stopping only SILO would not coordinate PostgreSQL or application state anyway.

A replica remains useful for availability and can optionally reduce read load, but it is not the backup or a consistency primitive. Live CSI snapshots remain a deployment-specific alternative only after SILO recovery tests on that exact storage backend; they are not the portable default.

## 1. Native capabilities and their boundaries

### 1.1 Erasure coding and versioning are protection, not independent backup

**Fact.** SILO splits objects into data and parity shards and needs the applicable read quorum to reconstruct an object. This addresses selected drive failures. It does not create a separate historical copy outside the deployment's failure and administrative domains. [Erasure coding](https://silo.pgsty.com/operations/concepts/erasure-coding/)

**Fact.** Versioning retains prior versions and represents ordinary deletion on a versioned bucket with a delete marker. An authorized explicit version deletion can still remove history unless Object Lock prevents it. Object Lock applies retention/legal-hold policy; it does not copy the object to an independent backup repository. [Versioning](https://silo.pgsty.com/administration/object-management/object-versioning/) · [Object Lock](https://silo.pgsty.com/administration/object-management/object-retention/)

**Implication.** Enable versioning where its capacity and deletion semantics fit d0, and consider Object Lock as a separate ransomware/retention control. Neither substitutes for encrypted off-site copies and restore tests.

### 1.2 Bucket and site replication

**Fact.** Bucket replication synchronizes eligible new objects, versions, and metadata according to rules. Site replication additionally covers buckets, many bucket configurations, IAM records, and access keys; it does not replicate site configuration, notification configuration, or lifecycle configuration. Site replication enables and requires versioning. [Bucket replication](https://silo.pgsty.com/administration/bucket-replication/) · [Site replication scope](https://silo.pgsty.com/operations/replication/multi-site-replication/#minio-site-replication-what-replicates)

**Fact.** Asynchronous replication is the default: the source `PUT` can complete before queueing replication. Even with synchronous replication, SILO documents that the source returns a successful `PUT` whether or not replication succeeds. Failed operations are retried a bounded number of times and can later be requeued by the scanner or reads. `PENDING` and `FAILED` are therefore expected operational states, not merely theoretical possibilities. [Replication consistency and retries](https://silo.pgsty.com/operations/replication/multi-site-replication/#synchronous-vs-asynchronous-replication) · [Replication queue](https://silo.pgsty.com/administration/bucket-replication/#minio-replication-process)

**Fact.** If delete replication is enabled, client-driven version deletes and delete markers can propagate. Current SILO does **not** replicate lifecycle-created delete markers or version purges, so peers can also diverge unless lifecycle policy is managed independently. Current release notes retain open multi-site delete-marker purge and replayed-bucket-creation limitations. [Delete replication](https://silo.pgsty.com/administration/bucket-replication/#minio-replication-behavior-delete) · [Current limitations](https://silo.pgsty.com/release/silo-20261112/#limits)

**Implication.** Replication can improve business continuity and recovery from infrastructure loss. It is not an immutable historical backup: lag can omit recent writes, replicated corruption/deletion can remove desired state, and lifecycle/configuration differences can make peer contents differ. Backup retention must be independent of replication queues and source credentials.

### 1.3 Metadata export and batch jobs

**Fact.** `mc admin cluster bucket export` exports one or all buckets' metadata to a ZIP for the corresponding import command. `mc admin cluster iam export` exports IAM metadata to a ZIP. Neither command's documentation says that object payloads are included. [Bucket export](https://silo.pgsty.com/reference/minio-mc-admin/mc-admin-cluster-bucket-export/) · [IAM export](https://silo.pgsty.com/reference/minio-mc-admin/mc-admin-cluster-iam-export/)

**Implication.** Collect both exports for compatible SILO restoration, while separately recording portable non-secret configuration needed to rebuild buckets and access policy. Treat the IAM archive as highly sensitive. Do not assume its ZIP schema, credentials, external OIDC state, TLS keys, or root credentials provide a portable or complete recovery of the surrounding system.

**Fact.** SILO batch replication can copy versions between MinIO deployments, but generic S3 targets use `mc mirror` behavior. Interrupted jobs restart their source scan, generic transfers can create additional destination versions on replay, and exactly-once delivery is not promised. [Batch replication behavior](https://silo.pgsty.com/administration/batch-framework-job-replicate/#behavior)

**Implication.** Batch replication is a curated copy/migration facility, not evidence of a restic-compatible, immutable, point-in-time backup. It may be useful for a second copy but does not remove the need for independent retention and restore verification.

### 1.4 `mc mirror` is not a complete versioned backup

**Fact.** Current `mcli 20261112` documentation says `mc mirror` synchronizes only the current object, without version information or metadata. The same documentation points to bucket/site replication when version history and metadata are required. [Current `mc mirror` contract](https://silo.pgsty.com/reference/minio-mc/mc-mirror/#syntax)

**Implication.** A bare `mc mirror` into a directory followed by restic is insufficient for the recommended backup. It can be a deliberately limited current-object migration option, but d0's default collector must enumerate versions and preserve metadata itself.

### 1.5 Service freeze is not an established backup barrier

**Fact.** The `mc admin service` page describes freeze as stopping incoming S3 API calls and unfreeze as resuming them; it does not specify a backup snapshot or application-consistency protocol. [`mc admin service`](https://silo.pgsty.com/reference/minio-mc-admin/mc-admin-service/)

**Fact.** At the reviewed Server commit, the admin handler signals peers and calls `freezeServices`; that function stores a channel used by `maxClients` to make later S3 requests wait. Requests carrying `X-Amz-Meta-Minio-Object-Perf` bypass that gate. The reviewed path contains no admitted-request drain, background scanner/lifecycle/healing barrier, or volume-snapshot coordination. [Admin service flow](https://github.com/pgsty/silo/blob/44e848fedf8cec3d8c0da4b1aa8422390a2b7a8b/cmd/admin-handlers.go#L570-L649) · [Freeze implementation](https://github.com/pgsty/silo/blob/44e848fedf8cec3d8c0da4b1aa8422390a2b7a8b/cmd/service.go#L80-L112) · [S3 request gate](https://github.com/pgsty/silo/blob/44e848fedf8cec3d8c0da4b1aa8422390a2b7a8b/cmd/handler-api.go#L309-L326)

**Implication.** Do not use freeze as evidence that a live volume or replica is stable. A future SILO release could define a stronger protocol, but that requires new primary evidence and recovery tests.

## 2. Is a paused or disconnected replica a valid backup source?

**Finding: not merely because it has stopped receiving changes.**

A disconnected target may contain a useful set of independently readable objects, but the source can have successful writes that never replicated, queued/failed work, replicated deletes, and lifecycle-driven divergence. Disconnecting also does not define which source operation the last target change corresponds to. Stopping incoming replication does not retrospectively establish a common source/target cut point.

A paused replica used for object collection has the same non-atomic listing and cross-object limits as the source, plus replication-lag limits. An empty pending/failed report, matching counts, or two identical inventories can support an operational audit but cannot prove a cluster-wide point-in-time snapshot. SILO's own replica-metadata audit explicitly says listings are not atomic snapshots and recommends pausing relevant changes or comparing repeated inventories before repair; it does not claim that repeated inventory creates atomicity. [Replica audit limitation](https://silo.pgsty.com/operations/replication/replica-metadata-audit/)

**Option.** Allow a replica as a read source only when the manifest records its deployment identity and replication status, all required versions can be read, and operators accept the additional possibility of missing unreplicated source data. Never label that backup “source-consistent as of T.” Keep backup history in restic independently of the replica so later replicated deletes cannot prune it.

## 3. Are live filesystem or CSI snapshots crash-consistent?

**Fact.** SILO's documented upgrade backup procedure stops application writers and then the storage container before an offline volume backup. It explains that background scanner, lifecycle, and healing workers continue mutating `.minio.sys` and object metadata, and calls archiving a live directory inconsistent. SILO also requires exclusive drive access and warns against direct manipulation of shards and metadata. [Documented offline contrast](https://silo.pgsty.com/compatibility/migration/#docker-backup) · [Exclusive drive access](https://silo.pgsty.com/operations/checklists/software/)

**Fact.** Kubernetes v1.36 describes `VolumeGroupSnapshot` as producing crash-consistent copies of a set of volumes at the same point in time, with write-order consistency supplied by supporting storage systems. Crash consistency means recovery resembles restarting after a crash; it is not a SILO-specific assertion that every in-memory operation, erasure-set view, and background metadata update is application-consistent. CSI/backend support is required. [Kubernetes v1.36 group snapshots](https://kubernetes.io/blog/2026/05/08/kubernetes-v1-36-volume-group-snapshot-ga/) · [Kubernetes volume snapshots](https://v1-36.docs.kubernetes.io/docs/concepts/storage/volume-snapshots/)

**Implication.** A storage snapshot may be crash-consistent at the block layer and still be unsuitable or unproven for SILO recovery. Independent snapshots of several PVCs are weaker still unless the backend provides a consistent group. SILO's exclusive-access rule also rules out treating its internal files as a portable object format.

**Option.** A single-node deployment may use a backend snapshot as an additional recovery layer only if the exact CSI driver documents the needed semantics and an isolated SILO instance successfully starts, heals if necessary, and passes signed object/version/metadata checks from the restored snapshot. Multi-node/multi-PVC deployments need a supported consistent group and distributed recovery tests. Until then, mark this option **Unknown**, not a safe online backup. It is not portable between Compose and Helm or across storage providers.

## 4. Object-level online backup through the S3 API

### 4.1 What the API makes possible

**Fact.** `ListObjectVersions` returns paginated object versions and delete markers, using both `NextKeyMarker` and `NextVersionIdMarker` for continuation. `GetObject` accepts `versionId`; checksum mode can return supported checksum metadata, and conditional requests accept an ETag precondition. AWS describes the ETag as an opaque resource-version identifier, not a universal whole-object MD5. [ListObjectVersions](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectVersions.html) · [GetObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html) · [S3 integrity and checksum types](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity.html)

**Fact.** Object tags, user metadata, retention, and legal hold are distinct data surfaces; listing an object does not capture all of them. Current SILO also has version-action authorization behavior, so a backup identity needs explicit version reads and the relevant tagging/retention/legal-hold read permissions rather than root. [S3 object metadata](https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingMetadata.html) · [SILO current authorization changes](https://silo.pgsty.com/release/silo-20261112/#authorization)

**Implication.** A portable collector can make a durable, independently encrypted representation of object versions without reading internal drives. It must preserve both data and metadata and must not trust an ETag as its integrity digest. Compute SHA-256 while streaming the downloaded bytes; additionally validate any applicable source checksum according to its algorithm and `COMPOSITE`/`FULL_OBJECT` semantics.

### 4.2 Required consistency and completeness contract

**Option — recommended.** Each run should follow this logical protocol (not an implementation prescription):

1. Record a random run ID, start time, source endpoint/deployment identity, exact Server/collector versions, selected buckets/prefixes, and requested version/metadata scope. Never record credentials or presigned URLs.
2. Export bucket and IAM metadata and record the export completion status and archive digest. Record non-secret Compose/Helm/SILO configuration through the project's normal configuration backup path.
3. Enumerate every selected bucket. For versioned buckets, exhaust `ListObjectVersions` pagination and include both versions and delete markers. For unversioned buckets, exhaust current-object pagination. Preserve page markers and detect malformed/truncated or repeated-cursor responses as errors.
4. For each listed data version, download that explicit version into immutable staging. Capture user/system metadata exposed by the API, tags, retention/legal hold where supported, storage/restore state, content length, source checksum metadata, and a local SHA-256. Delete markers need manifest entries, not object-body downloads.
5. Re-read identity/metadata sufficiently to detect a version disappearing or changing during collection. For an unversioned current object, use conditional reads where supported and compare the post-read identity; retry a bounded number of times on mutation. Continuing churn, deletion, access denial, short reads, digest mismatch, or unsupported required metadata is a failure, not a silent skip.
6. Write a canonical manifest containing per-entry observation times, bucket/key/original version ID, latest/delete-marker flags, sizes, digests, metadata-document locations, and any explicitly unsupported property. Include collection start/end and a terminal `complete: true` record only after every required entry succeeds.
7. Run restic against immutable staging only after that terminal record exists. Record the restic snapshot ID and manifest digest together. An interrupted staging directory, failed export, missing object, or incomplete listing is never published as a successful snapshot.

A second inventory can be compared to detect churn and quantify changes, but it does not prove atomicity and must not be used to upgrade the consistency label. Metadata belonging to one version can also be observed at a different time from its body; the manifest must not hide that interval.

### 4.3 What “complete” still does not mean

- Objects written after their listing page passed can belong to the next run, not this one.
- Different keys can come from different times; related application objects can be mutually inconsistent.
- Bucket/IAM exports need not correspond to any object's observation time.
- In-progress multipart uploads are not committed object versions. Exclude their private parts by default and record that exclusion; do not rely on the currently limited `ListMultipartUploads` behavior as a consistency mechanism. [Current limitation](https://silo.pgsty.com/release/silo-20261112/#limits)
- Archived/tiered objects requiring rehydration, SSE-C objects without the correct key, or external KMS objects that cannot be decrypted are not silently “backed up.” They require an explicit supported path or a failed run.
- Portable restoration may not recreate original version IDs, creation times, storage-class transitions, or provider-specific ACL/retention behavior. The original IDs remain lookup keys in the manifest; exact fidelity is **Unknown** until tested against the destination.

These constraints are preferable to a cold-volume claim because they are visible, testable, and scoped per object rather than hidden behind a “snapshot succeeded” message.

## 5. Options compared

| Method | Online? | Independent history? | Consistency/fidelity boundary | Portable default? |
| --- | --- | --- | --- | --- |
| Erasure coding / versioning | Yes | No independent failure domain | Availability and local prior versions; authorized deletion and site loss remain | No; complementary controls |
| Bucket/site replication | Yes | No; deletes and operational state can propagate | Async lag by default; sync `PUT` can still succeed after replication failure; scope differences | No; complementary BC/DR |
| Paused replica collection | Yes for source | Only if separately archived | Replica cut point unknown, plus online-listing limits | Optional read source, not proof |
| `mc mirror` + restic | Yes | Yes in restic, but current objects only | Omits version history and object metadata | No |
| Live volume/CSI snapshot | Yes | If copied to independent storage | Backend crash consistency is not proven SILO application consistency | No; validated deployment-specific extra |
| Freeze + live snapshot | Brief S3 queueing | If copied independently | No demonstrated admitted-work drain/background/storage barrier | No |
| **Version-aware S3 collection + restic** | **Yes** | **Yes** | **Per-version observations; no cross-object atomicity; restore fidelity tested** | **Recommended** |

## 6. Recommended operational design

### 6.1 Repository and credential separation

**Option — recommended.**

- Use one restic repository per retained SILO deployment, separate from the PostgreSQL repositories and from the source SILO storage failure domain. Pin restic `0.20.0` or a later reviewed version and record the binary/version with each run.
- Give the collector a dedicated least-privilege, read-only source identity with only required bucket/version/metadata read operations. Use a separate administrative identity for native exports if those APIs require it; never use application runtime credentials or root for routine object reads.
- Give the backup writer only repository access needed to add/read snapshots. Run `forget`/`prune` from a separate maintenance identity and schedule. Restic documents that these operations require full read/write/delete access and recommends a separately secured client for maintenance on append-only repositories. [Restic maintenance security](https://github.com/restic/restic/blob/v0.20.0/doc/060_forget.rst#security-considerations-in-append-only-mode)
- Encrypt transport to SILO and to the repository. Restic supplies repository encryption; also protect staging, IAM exports, configuration, caches, logs, keys, and recovery credentials. Restic encryption does not make plaintext staging safe on a shared host.
- Keep repository keys and recovery configuration available outside both the source deployment and a single backup runner. Test credential revocation and key recovery without exposing secrets in UI or logs.

### 6.2 Scheduling, overlap, and retries

**Option — recommended defaults, all configurable.**

- Run once daily through a dedicated Compose backup runner and a Helm CronJob, independent of Celery Beat. Use a per-deployment lock/deployment identity so Compose and Kubernetes cannot write the same staging area concurrently.
- Forbid overlap. On Kubernetes use `concurrencyPolicy: Forbid`, bounded `activeDeadlineSeconds`, and an explicit `startingDeadlineSeconds` policy. On Compose, an already-held lock causes a missed-run record and alert rather than a second collector. [Kubernetes v1.36 CronJobs](https://v1-36.docs.kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)
- Use bounded exponential backoff with jitter for transient list/get/export/repository operations. Do not retry permanent authorization, checksum, or unsupported-feature errors indefinitely. Do not automatically replay an entire large run many times after the deadline.
- At the next schedule, start a fresh run with a new manifest; restic deduplication can reuse unchanged staged content, but no previous manifest cursor is treated as an atomic resume point. Record missed deadlines and skipped overlaps as failures requiring attention, not successes.
- Set resource requests/limits, temporary-space quotas, bandwidth/concurrency limits, and a maximum run duration from measured object count/size. “Daily” is a schedule, not a proven RPO.

### 6.3 Failure semantics

**Option — recommended.** The run is all-or-nothing at the success-publication boundary, not a transaction against SILO:

- A partial staging area can be retained briefly, encrypted/access-restricted, for diagnosis or safe restart, but it receives no successful restic snapshot and no normal retention eligibility.
- Any required export/list/object/metadata/digest/restic error makes the run `failed`. Report counts of succeeded and failed entries without converting progress into partial success.
- Never delete or overwrite the last successful snapshot because a newer collection failed. Retention runs only against published successful snapshots and preserves the last successful snapshot until another successful snapshot exists. It also preserves the last restore-verified snapshot until a newer snapshot passes a drill; these can be the same snapshot.
- Surface stale backups from both wall-clock age and missed schedules. A restic snapshot existing is necessary but not sufficient for “healthy.”
- A failed prune/check/maintenance job is separate from collection status and must not be hidden by a later successful collection.

### 6.4 Finite retention and integrity checks

**Fact.** Restic `forget` removes snapshot records; `prune` reclaims unreferenced data. Pruning locks the repository and prevents backups from completing, so maintenance needs its own non-overlapping window. Restic recommends `check` after pruning. [Restic forget/prune](https://github.com/restic/restic/blob/v0.20.0/doc/060_forget.rst#removing-backup-snapshots)

**Fact.** Plain `check` verifies repository structure but does not read every pack file. `--read-data` reads all packs; `--read-data-subset=n/t` supports deterministic rotating coverage, while percentage/size subsets are random and do not guarantee eventual full coverage. [Restic integrity checking](https://github.com/restic/restic/blob/v0.20.0/doc/045_working_with_repos.rst#checking-integrity)

**Option — recommended.** Start with a finite policy of 7 daily, 4 weekly, and 6 monthly successful snapshots, configurable before deployment. Protect the last successful snapshot until a replacement succeeds and the last restore-verified snapshot until a newer snapshot passes a drill; these are at most two protected snapshots and can coincide. Use wall-clock `--keep-within*` constraints where an absolute age bound is required: restic's calendar count options count periods that contain snapshots and therefore can span longer after missed runs. Preview policy changes with `forget --dry-run`; group/filter by deployment so one deployment cannot prune another. Run prune in a separate window and `check` afterward.

Run structural checks after maintenance, rotate deterministic data subsets often enough to cover the whole repository within a stated interval, and run full `--read-data` when capacity/egress budget allows. Integrity checks do not replace restore drills: they prove repository readability/integrity, not correct S3 reconstruction or application usability.

### 6.5 Isolated restore drills and objectives

**Option — required acceptance and recurring drill.**

1. Select an explicit successful restic snapshot ID; do not ambiguously use `latest` across mixed paths/hosts.
2. Restore into an empty isolated filesystem target and validate the terminal manifest, entry count, schema/version, and manifest/content SHA-256 digests before contacting a destination.
3. Create an isolated SILO/S3 destination with no production bucket names, routes, credentials, lifecycle replication, or public exposure. Restore native metadata with the matching SILO/mcli version where that path is supported; separately test the portable configuration reconstruction path.
4. Rehydrate objects and metadata in recorded version order where the destination supports it. Record source-to-destination version-ID mapping rather than assuming IDs can be preserved. Do not point application writers at the destination during verification.
5. Verify signed reads of every sampled—and for small test datasets every—object version, exact bytes/SHA-256, delete markers, user metadata, tags, content properties, retention/legal hold, bucket settings, and authorization boundaries. Explicitly record properties that could not be restored; they prevent an unqualified full-fidelity pass.
6. Run a disposable write/read/delete/readback test to show the destination is usable, then destroy the isolated destination and any restored secrets according to policy.
7. Record drill duration, bytes/versions, destination/version, failures and exclusions. A recovery point becomes `restore-verified` only for the exact snapshot and destination capability set that passed.

Restic documents isolated filesystem restore and warns that in-place restore can leave partial state; it also overwrites existing files by default. This supports keeping restore tooling isolated and deliberate rather than treating restore as an idempotent production sync. [Restic restore](https://github.com/restic/restic/blob/v0.20.0/doc/050_restore.rst#restoring-from-a-snapshot)

**RPO/RTO rule.** Do not promise numerical objectives from a daily schedule. Report both the successful collection interval and the oldest per-object observation needed for a proposed restore; the last **restore-verified** recovery point can be older and must also be shown. Measure RTO through full isolated recovery drills under representative size and throttling. Product RPO/RTO targets remain **Unknown** until operators choose them and measurements demonstrate them; no research result can guarantee future outage duration or application consistency.

## 7. UI, status, and operator behavior

**Option — recommended.** Present backup and recovery as separate state machines:

| State | Required meaning |
| --- | --- |
| `running` | Current phase, run ID, start time, bytes/versions processed; never shown as a recovery point |
| `succeeded` | Complete manifest and restic snapshot exist; label **online per-object-version collection — not a point-in-time application snapshot** |
| `failed` / `missed` | Export/list/read/metadata/digest/restic failure, deadline, or overlap skip; retain actionable sanitized error and last successful snapshot separately |
| `maintenance-degraded` | Prune/check failed or data verification is overdue; do not erase collection history |
| `restore-verified` | Exact snapshot ID, destination capabilities, drill end time, measured duration, and any fidelity exclusions |

Show schedule/overlap policy, source and restic versions, collection interval, scope, object/version counts, bytes, skipped required entries (must be zero for success), manifest digest, restic snapshot ID, last check scope/time, last successful collection, and last restore-verified recovery point. Never replace the older verified timestamp when a new untested snapshot arrives.

The UI must not claim “consistent,” “zero data loss,” “application-consistent,” “RPO 24h,” or “restore supported” merely because a mirror, replication setup, freeze, CSI snapshot, or restic command returned zero. Warnings should link to the actual consistency scope and failed property. Restore previews should show destination isolation, version-ID mapping limitations, and any overwrite risk; production in-place restore should not be the default action.

Do not display IAM export contents, access keys, STS tokens, SSE-C/KMS secrets, repository passwords, presigned URLs, or sensitive object metadata. Audit who started, changed retention on, pruned, restored, or downloaded a backup.

## 8. ADR consequence and validation gates

**Recommendation.** Replace the ADR phrase “explicitly offline SILO volume snapshots” with “online version-aware S3 collection into a separate encrypted restic repository, with explicit non-atomic consistency limits and isolated restore verification.” Keep “portable application behavior and honest provider/consistency boundaries”; remove the implication that zero-downtime backup is impossible. This research branch does not edit the ADR or implement the change.

Before production implementation claims support, require:

1. Integration tests against the exact SILO pin for deep pagination, Unicode keys, null/versioned/delete-marker entries, overwrites/deletes during collection, multipart-composed objects, empty objects, tags/metadata, Object Lock, and authorization denial.
2. Fault injection after every listing page, object download, export, manifest write, and restic phase; prove no partial run becomes successful and no failed run prunes the last good snapshot.
3. Restore interoperability tests for every supported destination class. Document unrecoverable original version IDs or provider-specific fields rather than silently dropping them.
4. Capacity/API-cost benchmarks for version enumeration and per-version metadata calls, including very large buckets and continuous churn.
5. Explicit decisions for tiered/archived data, SSE-C/KMS availability, incomplete multipart uploads, ACLs, object retention, external IAM/Keycloak/TLS recovery, and whether unsupported required properties fail the whole run.
6. A successful isolated drill before enabling the UI's restore-verified state, then recurring drills and after every relevant SILO/restic/collector/storage-backend upgrade.

## 9. Primary source register

All sources below were consulted on 2026-12-03. SILO page content was checked locally at documentation commit `ccb831e9b400da1ad9e6468db76122c816b3f04d`; source-code links use the exact Server release commit. Restic documentation links use the `v0.20.0` tag rather than moving `stable` documentation.

### PGSTY SILO

- [SILO 20261112 release, exact components and open limitations](https://silo.pgsty.com/release/silo-20261112/)
- [Server source at `44e848fedf8cec3d8c0da4b1aa8422390a2b7a8b`](https://github.com/pgsty/silo/tree/44e848fedf8cec3d8c0da4b1aa8422390a2b7a8b)
- [Documentation source at `ccb831e9b400da1ad9e6468db76122c816b3f04d`](https://github.com/pgsty/silo.pgsty.com/tree/ccb831e9b400da1ad9e6468db76122c816b3f04d)
- [Erasure coding and quorum](https://silo.pgsty.com/operations/concepts/erasure-coding/)
- [Bucket replication, deletes, queues, and sync/async behavior](https://silo.pgsty.com/administration/bucket-replication/)
- [Site replication scope and limitations](https://silo.pgsty.com/operations/replication/multi-site-replication/)
- [Replica metadata audit and non-atomic listing warning](https://silo.pgsty.com/operations/replication/replica-metadata-audit/)
- [Bucket metadata export](https://silo.pgsty.com/reference/minio-mc-admin/mc-admin-cluster-bucket-export/)
- [IAM metadata export](https://silo.pgsty.com/reference/minio-mc-admin/mc-admin-cluster-iam-export/)
- [Batch replication and retry semantics](https://silo.pgsty.com/administration/batch-framework-job-replicate/)
- [`mc mirror` current-object limitation](https://silo.pgsty.com/reference/minio-mc/mc-mirror/)
- [`mc admin service` freeze/unfreeze](https://silo.pgsty.com/reference/minio-mc-admin/mc-admin-service/)
- [Offline volume-backup contrast in the migration guide](https://silo.pgsty.com/compatibility/migration/#docker-backup)
- [Exclusive storage-drive access](https://silo.pgsty.com/operations/checklists/software/)
- [Object versioning](https://silo.pgsty.com/administration/object-management/object-versioning/)
- [Object Lock and retention](https://silo.pgsty.com/administration/object-management/object-retention/)

### Amazon S3 API references

These define the general S3 request/response surfaces used by the proposed collector; they are not a claim that every provider implements every optional feature. Provider/SILO capability tests remain required.

- [`ListObjectVersions`](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectVersions.html)
- [`GetObject`, version selection, conditional reads, and checksum responses](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html)
- [`HeadObject`](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html)
- [Object metadata surfaces](https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingMetadata.html)
- [Object integrity and checksum algorithms/types](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity.html)
- [S3 strong consistency, which does not create multi-object transactions](https://docs.aws.amazon.com/AmazonS3/latest/userguide/Welcome.html#ConsistencyModel)

### restic 0.20.0

- [Release and exact source commit, 2026-11-19](https://github.com/restic/restic/releases/tag/v0.20.0)
- [Repository preparation and encryption/password model](https://github.com/restic/restic/blob/v0.20.0/doc/030_preparing_a_new_repo.rst)
- [Snapshot listing and integrity checking](https://github.com/restic/restic/blob/v0.20.0/doc/045_working_with_repos.rst)
- [Forget, prune, retention, locking, and maintenance security](https://github.com/restic/restic/blob/v0.20.0/doc/060_forget.rst)
- [Restore behavior and in-place warning](https://github.com/restic/restic/blob/v0.20.0/doc/050_restore.rst)

### Kubernetes

- [v1.36 Volume Group Snapshot GA: crash consistency and write-order scope](https://kubernetes.io/blog/2026/05/08/kubernetes-v1-36-volume-group-snapshot-ga/)
- [Kubernetes v1.36 VolumeSnapshot API concepts](https://v1-36.docs.kubernetes.io/docs/concepts/storage/volume-snapshots/)
- [Kubernetes v1.36 CronJob scheduling and concurrency](https://v1-36.docs.kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)
- [Kubernetes CSI group snapshot implementation requirements](https://kubernetes-csi.github.io/docs/group-snapshot-restore-feature.html)
