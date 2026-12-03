# Research: SILO, Keycloak STS, and boto3 object storage

- **Issue:** [davprs/d0#25](https://github.com/davprs/d0/issues/25)
- **Research date:** 2026-12-03
- **Scope:** integration and security facts for a possible d0 `storage.s3` capability using PGSTY SILO, Keycloak, and a Python boto3 adapter.
- **Non-scope:** implementing d0, selecting d0 policy, deploying a test cluster, or treating AWS/MinIO documentation as proof of SILO behavior where SILO documents a difference.

## Reading conventions

**Fact** means a statement supported by the linked primary documentation. **Version-sensitive** marks a value or behavior that must be rechecked when pinning or upgrading components. **Integration implication** is an inference from those facts, not a vendor guarantee. **Decision required** identifies a d0 product or operations choice; this report deliberately does not make that choice.

SILO is PGSTY's independently maintained MinIO fork, **not upstream MinIO**. Current SILO pages retain names such as `MINIO_*`, `/minio/*`, `mc`, and “MinIO” in inherited interface documentation. Those names describe compatibility surfaces; they do not make an upstream MinIO release matrix or support statement applicable to SILO. The Helm chart explicitly describes SILO as independent and documents the retained interfaces. [SILO versions](https://silo.pgsty.com/compatibility/versions/) · [SILO Helm chart README](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/README.md)

## Executive findings

1. **Pin a coherent PGSTY stack, not independent “latest” images.** The current published SILO baseline is Server `RELEASE.2026-11-12T00-00-00Z`, embedded Console `2.7.2`, `mcli 20261112`, `silo-pkg 3.16.1`, and Helm chart `7.0.5`. PGSTY supports its maintained stack; upstream MinIO/MC compatibility is best effort. [Source](https://silo.pgsty.com/compatibility/versions/)
2. **The Keycloak integration recipe is older than the current Keycloak documentation.** SILO says its guide was written and tested with Keycloak `21.0.0`; current Keycloak documentation reviewed here is `26.8.2`. The protocol flow is clear, but current-version UI steps, mapper behavior, token shape, and hardening must be tested rather than represented as a certified combination. [SILO guide](https://silo.pgsty.com/operations/external-iam/configure-keycloak-identity-management) · [Keycloak 26.8.2 guide](https://www.keycloak.org/docs/26.8.2/server_admin/)
3. **Console SSO and S3 access are separate steps.** OIDC authenticates a user and supplies claims. SILO STS `AssumeRoleWithWebIdentity` exchanges a valid JWT for an access key, secret key, session token, and expiration; boto3 then signs S3 requests with those credentials. A Keycloak bearer token is not itself an S3 access-key/secret-key pair. [SILO STS](https://silo.pgsty.com/developers/security-token-service/AssumeRoleWithWebIdentity/)
4. **Authorization defaults to deny.** SILO can derive policy from a JWT claim or from a provider RolePolicy selected by `RoleArn`. Only one claim-based OIDC provider is supported per deployment. A missing or unmatched claim grants no permissions. RolePolicy is SILO's recommended method, but choosing between it and claim-based policy remains a d0 decision. [Source](https://silo.pgsty.com/administration/identity-access-management/oidc-access-management)
5. **Do not assume boto3's built-in web-identity provider will refresh against SILO.** AWS documents automatic in-memory caching and refresh for that provider through calls to **AWS STS**. SILO has a modeled-compatible STS API but is a different endpoint and implementation. A custom endpoint, SILO `RoleArn`, token renewal, and refresh behavior require an actual interoperability test or an explicit refreshable credential provider. [boto3 credentials](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html#assume-role-with-web-identity-provider) · [SILO STS](https://silo.pgsty.com/developers/security-token-service/AssumeRoleWithWebIdentity/)
6. **Persistent storage is not a backup, and health is not a CRUD acceptance test.** Docker named volumes and Kubernetes PVCs preserve data across ordinary container/Pod replacement, but teardown flags and reclaim policies matter. SILO readiness can succeed before storage and IAM finish loading. Acceptance therefore needs a bounded signed write/read/delete/readback check and a real restore drill. [Health](https://silo.pgsty.com/operations/monitoring/healthcheck-probe) · [Docker volumes](https://docs.docker.com/engine/storage/volumes/) · [Kubernetes PVs](https://kubernetes.io/docs/concepts/storage/persistent-volumes/)
7. **Deletion and retention semantics must be explicit.** Versioning can preserve prior versions after overwrite or delete-marker creation. Object Lock can prevent physical deletion; `COMPLIANCE` retention and legal holds bind even root. Lifecycle expiration respects active retention. A generic “delete means bytes are gone” contract would be incorrect. [Versioning](https://silo.pgsty.com/administration/object-management/object-versioning/) · [Object Lock](https://silo.pgsty.com/administration/object-management/object-retention/) · [Expiration](https://silo.pgsty.com/administration/object-management/create-lifecycle-management-expiration-rule/)

## 1. Releases and compatibility boundaries

### 1.1 Current documented baseline

| Component | Current value found on 2026-12-03 | Compatibility consequence |
| --- | --- | --- |
| SILO Server | `RELEASE.2026-11-12T00-00-00Z` (`20261112`) | Use PGSTY release and upgrade notes, not an upstream MinIO version assumption. |
| Embedded Console | `2.7.2` | Console and Server move together in the published server baseline. |
| `mcli` | `20261112` | Use the maintained client baseline for administration and jobs. |
| `silo-pkg` | `3.16.1` | Server security and OIDC behavior can depend on this embedded module. |
| Helm chart | `7.0.5` | Pin chart and image together; the chart README warns against image-only rollback. |
| Keycloak documentation | `26.8.2` | Current administrative guidance, not the version used in SILO's tested recipe. |
| boto3 / botocore documentation | `1.44.18` | Credential and configuration observations are versioned to this documentation. |

The SILO version matrix also lists KES as a separate optional external key service; it is not evidence that encryption at rest has been selected or configured. [SILO component versions](https://silo.pgsty.com/compatibility/versions/)

**Version-sensitive:** the chart source at the current Server tag defaults to `image.repository: pgsty/silo` and the matching timestamped image tag. Its default `mode` is `distributed` with `replicas: 16`, not a single-node installation. Its standalone example sets `mode=standalone`, `replicas=1`, and disables persistence specifically for a disposable installation. A durable single-node deployment therefore needs deliberate mode/replica and persistence settings rather than copying that disposable example. [values.yaml](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/values.yaml) · [chart README](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/README.md)

**Version-sensitive:** current SILO retention and IAM pages describe security fixes introduced in `20261018` and `20261109`. Examples include requiring retention permissions and governance-bypass controls, refusing incomplete policy loads, and enforcing Object Lock across additional deletion and lifecycle paths. Updating only a client or Console does not patch the Server. This makes the exact Server pin security-relevant, not merely a feature choice. [Object Lock](https://silo.pgsty.com/administration/object-management/object-retention/) · [User management](https://silo.pgsty.com/administration/identity-access-management/minio-user-management/)

### 1.2 What compatibility does and does not establish

The Helm chart states that `MINIO_*` variables, `/minio/*` routes, `minio_*` metrics, `x-minio-*` headers, and existing `.minio.sys` storage remain compatible. It also states that new installations default to SILO resource names and that upgrades must preserve resource identity and immutable fields. These are specific compatibility guarantees, not a blanket promise that every upstream client, AWS STS provider, or future MinIO release is supported. [Chart compatibility contract](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/README.md)

SILO's STS API is modeled after AWS `AssumeRoleWithWebIdentity` and shares request/response elements, but its own page supplies SILO-specific duration, policy, and `RoleArn` behavior. boto3's S3 API compatibility and boto3's AWS STS credential-provider compatibility are therefore separate questions. [SILO STS](https://silo.pgsty.com/developers/security-token-service/AssumeRoleWithWebIdentity/)

**Decision required:** exact image/chart/client pins, supported upgrade cadence, whether upgrades are tested on a persistent volume before rollout, and the minimum Keycloak and Python/boto3 versions d0 claims to support.

## 2. Compose and Helm single-node deployment facts

### 2.1 Topology and failure domains

A single-node SILO deployment exposes two distinct HTTP surfaces: the S3 API (conventionally port `9000`) and Console (`9001`). Keycloak is another service with its own availability and TLS requirements. The application needs network access to both Keycloak (to obtain/renew identity tokens when that flow is used) and SILO (STS and S3). SILO needs bidirectional OIDC connectivity to Keycloak for discovery and token validation. [SILO Keycloak prerequisites](https://silo.pgsty.com/operations/external-iam/configure-keycloak-identity-management)

**Integration implication:** one SILO process and one data volume remain a single failure domain even if Compose restarts the container or Kubernetes reschedules the Pod. Persistence protects against ordinary process replacement, not host, disk, site, accidental-volume-deletion, or all data-corruption failures. High availability and disaster recovery are not established by a healthcheck or by using S3-compatible APIs.

### 2.2 Compose persistence, startup, and teardown

Docker volumes live outside a container's writable layer. Named volumes persist after container removal and are not automatically removed while unused. Compose reuses a declared named volume across subsequent `up` operations. Anonymous volumes also persist by default, but are not automatically reused by a later `up`; Docker explicitly recommends named volumes or explicit bind paths for data that must survive updates. [Docker volumes](https://docs.docker.com/engine/storage/volumes/) · [Compose down](https://docs.docker.com/reference/cli/docker/compose/down/)

`docker compose down` normally removes service containers and networks, not named volumes. `down --volumes` / `down -v` removes named volumes declared in the Compose file and anonymous volumes attached to containers. External networks and volumes are not removed. [Compose down](https://docs.docker.com/reference/cli/docker/compose/down/)

Compose `depends_on` alone only establishes container start order. `condition: service_healthy` waits for a dependency's configured healthcheck, while `service_completed_successfully` is suitable for an initialization job. A restart policy handles process failure; it does not assert S3 functionality. [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/)

**Integration implication:** a robust Compose shape needs a named data volume, explicit TLS material/trust, a SILO healthcheck, and bounded retry around initialization and application CRUD. “Container running,” “healthy,” and “a test object can be written and read” are different gates.

### 2.3 Helm persistence and exposure

The chart declares Kubernetes `1.19` or later and Helm `3` as prerequisites, plus a PersistentVolume provisioner when persistence is enabled. At chart `7.0.5`, persistence defaults to enabled, the data mount is `/export`, the default access mode is `ReadWriteOnce`, and the example default request is `500Gi`. `persistence.existingClaim` selects a manually managed PVC; `storageClass` controls dynamic provisioning behavior. These defaults are chart inputs, not recommended d0 capacity or reclaim policy. [chart README](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/README.md) · [values.yaml](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/values.yaml)

Kubernetes PVCs request storage independently of Pod lifetime, but the backing PersistentVolume's reclaim policy determines what happens when a claim is released. PVC retention and deletion behavior must be checked in the rendered resources and Kubernetes version rather than inferred from “persistent” in the resource name. The chart README also says PVCs **may remain** after `helm uninstall` and must be inspected before manual deletion. [Kubernetes PV lifecycle](https://kubernetes.io/docs/concepts/storage/persistent-volumes/) · [chart README](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/README.md)

The chart defaults API and Console Services to `ClusterIP`, on ports `9000` and `9001`; Ingress is disabled by default. Exposure, ingress TLS termination versus TLS to SILO, and the public names used in endpoint URLs and OIDC redirects are deployment choices. [values.yaml](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/values.yaml)

### 2.4 TLS and trust

The chart's `tls.enabled` default is `false`. To enable SILO TLS it expects a Secret containing `public.crt` and `private.key`, selected with `tls.certSecret`; additional trusted CAs can be supplied through `trustedCertsSecret`. [Chart TLS instructions](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/README.md)

boto3 supports a custom CA bundle through `AWS_CA_BUNDLE`, `ca_bundle` in configuration, or the client's `verify` setting. Certificate hostname/SAN coverage must match the endpoint clients actually call. Internal service names, external ingress names, and presigned URL hosts can differ, so all three need validation. [boto3 configuration](https://docs.aws.amazon.com/boto3/latest/guide/configuration.html) · [botocore Config](https://botocore.amazonaws.com/v1/documentation/api/latest/reference/config.html)

**Integration implication:** disabling verification may make a development test pass while removing server authentication; it is not a production TLS design. TLS protects transport and does not by itself configure object encryption at rest.

### 2.5 Health and readiness

SILO exposes unauthenticated `/minio/health/live`, `/minio/health/ready`, `/minio/health/cluster`, and `/minio/health/cluster-read` endpoints and provides `silo healthcheck [live|ready|cluster|cluster-read]` for containers without `curl` or `mc`. The native command can use an explicit HTTP(S) URL. Its documentation cautions that readiness may pass before storage and IAM have fully loaded. [SILO healthcheck](https://silo.pgsty.com/operations/monitoring/healthcheck-probe)

Kubernetes startup probes can delay liveness/readiness checks during slow startup; readiness controls whether a Pod receives traffic, while liveness controls restart. They do not replace application-level dependency retry. [Kubernetes probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/)

### 2.6 Backup and restore

Docker documents mounting a volume into a temporary container and archiving its contents with `tar`, then restoring that archive into a volume. This demonstrates volume portability; it does not claim a live, application-consistent SILO snapshot. [Docker volume backup/restore](https://docs.docker.com/engine/storage/volumes/#back-up-restore-or-migrate-data-volumes)

**Integration implication:** a d0 backup claim needs a defined consistency procedure, protection for SILO configuration/IAM/TLS material as well as object data, encryption/access control for backup artifacts, and an isolated restore test. It also needs RPO/RTO and retention choices. Versioning, replication, PVC snapshots, and volume archives solve different problems and should not be substituted for a tested restore without evidence.

**Decision required:** Compose bind mount versus named volume; Helm StorageClass/PVC/reclaim settings; capacity; external exposure; certificate issuance and rotation; backup mechanism, consistency, schedule, encryption, retention, RPO/RTO, and restore ownership.

## 3. Keycloak OIDC and SILO authorization

### 3.1 Console OIDC versus STS

The interactive sequence is:

1. A user chooses the configured OIDC provider in SILO Console.
2. SILO uses OIDC Authorization Code flow with Keycloak. SILO documents that implicit flow is not supported.
3. Keycloak authenticates the user and returns tokens/claims through the client configuration and protocol mappers.
4. SILO assigns Console permissions through the configured claim or RolePolicy mechanism.

The application sequence is related but distinct:

1. An application obtains a suitable Keycloak JWT using the chosen user or workload flow.
2. It POSTs `Action=AssumeRoleWithWebIdentity`, `Version=2011-06-15`, and `WebIdentityToken` to SILO, optionally with `DurationSeconds`, an inline `Policy`, and/or `RoleArn`.
3. SILO validates the JWT and returns `AccessKeyId`, `SecretAccessKey`, `SessionToken`, and `Expiration`.
4. The S3 client supplies all three credential values, including the session token, when signing requests.
5. Before expiration, the application must be able to renew the Keycloak token and repeat the STS exchange; SILO's Keycloak guide explicitly says applications should regenerate the JWT, STS token, and credentials before retrying expired operations.

[SILO Keycloak guide](https://silo.pgsty.com/operations/external-iam/configure-keycloak-identity-management) · [SILO OIDC access management](https://silo.pgsty.com/administration/identity-access-management/oidc-access-management) · [SILO STS API](https://silo.pgsty.com/developers/security-token-service/AssumeRoleWithWebIdentity/)

**Version-sensitive:** if `DurationSeconds` is omitted, current SILO retains the validated JWT's `exp` rather than substituting a fixed one-hour default. An explicit duration is documented as 900 to 31,536,000 seconds absent a server override; `MINIO_STS_DURATION` can override the explicit duration. These details must be tested with the selected token lifetimes and server settings. [SILO STS duration](https://silo.pgsty.com/developers/security-token-service/AssumeRoleWithWebIdentity/)

### 3.2 Claims, RolePolicy, and token shape

| Model | SILO behavior | Operational consequence |
| --- | --- | --- |
| JWT claim | SILO defaults to the `policy` claim (configurable), maps its value(s) to SILO policies, and can intersect them with an inline session policy. | Individual or group token attributes can select policies. Missing/unmatched values yield no access. Only one claim-based OIDC provider is allowed per deployment. |
| RolePolicy / `RoleArn` | All successful requests using that provider's `RoleArn` receive the policies configured for its RolePolicy. | Policy is managed in SILO rather than emitted as individual policy names in every token. OIDC policy variables can still distinguish users/prefixes. SILO recommends this model. |

[SILO OIDC access management](https://silo.pgsty.com/administration/identity-access-management/oidc-access-management)

Keycloak protocol mappers tailor claims per client; client scopes can be shared and conditionally included, and audience mappers restrict the clients for which a token is intended. Roles, groups, user attributes, and service-account role mappings are different sources that can be mapped into tokens. A claim's mere presence in Keycloak does not prove that it appears in the access token presented to SILO. [Keycloak clients and mappers](https://www.keycloak.org/docs/26.8.2/server_admin/#_protocol-mappers) · [Keycloak client scopes](https://www.keycloak.org/docs/26.8.2/server_admin/#_client_scopes) · [Audience support](https://www.keycloak.org/docs/26.8.2/server_admin/#audience-support)

**Integration implication:** inspect a redacted test token payload and verify issuer, audience, subject, expiry, scopes, and the exact policy/group/username claims consumed by SILO. Do not paste live tokens into public debugging tools or test logs. Avoid permissive redirect URIs outside a disposable test; SILO's old guide uses examples such as `*`, while current Keycloak security guidance calls out unspecific redirect URIs as a threat. [Keycloak threat mitigation](https://www.keycloak.org/docs/26.8.2/server_admin/#unspecific-redirect-uris_server_administration_guide)

### 3.3 Human users, Keycloak service accounts, and SILO access keys

“Service account” is overloaded and must be kept separate:

- A **Keycloak service account** belongs to a Keycloak client and can obtain an access token using the client-credentials flow. Its permissions come from roles assigned to that client's service account. It is an OAuth/OIDC workload identity, not an S3 access key. [Keycloak service accounts](https://www.keycloak.org/docs/26.8.2/server_admin/#_service_accounts)
- A **SILO access key** (formerly called a service account) is a child identity of a SILO user, including an externally managed user. It inherits parent/group permissions and can have an inline policy that only narrows them. It cannot log into Console and does not expire until the key or parent is removed. [SILO access keys](https://silo.pgsty.com/administration/identity-access-management/minio-user-management/#access-keys)
- **STS credentials** are temporary access/secret/session credentials derived from a supported token exchange. Their authorization comes from the selected claim or RolePolicy; an inline session policy can narrow JWT-claim-derived access.

A user-driven web request can plausibly use user OIDC + STS; an unattended worker has no interactive browser session and may instead use a Keycloak workload token + STS or a provisioned SILO access key. Those alternatives have different revocation, expiration, rotation, audit attribution, and secret-storage properties. The documentation does not choose between them for d0.

SILO strongly discourages root credentials for regular client access in every environment, recommends per-client least privilege, and warns against the default `minioadmin`/`minioadmin` credentials. [SILO root guidance](https://silo.pgsty.com/administration/identity-access-management/minio-user-management/#minio-root-user)

**Version-sensitive:** SILO documents optional Keycloak Admin API checks to discover disabled/deleted users before their last token expires. Without that integration, access can remain until token/STS expiry. The guide's example assigns an administrative role to the Keycloak client; that privilege and its revocation benefit need a dedicated security review rather than automatic copying. [SILO Keycloak Admin API section](https://silo.pgsty.com/operations/external-iam/configure-keycloak-identity-management#enable-the-keycloak-admin-rest-api)

**Decision required:** claim versus RolePolicy; user/workload credential model; trusted claim and audience design; token and STS TTLs; optional Admin API integration; access-key creation ownership, parent identity, rotation, revocation, and audit attribution.

## 4. boto3 and botocore integration

### 4.1 S3 endpoint and SigV4 configuration

boto3 accepts a custom S3 `endpoint_url`; SigV4 is the default signature version, and `Config` supports explicit signature and S3 addressing settings. A typical configuration surface is therefore the endpoint URL, a region string used in signing, credentials, CA bundle, and (where needed) path-style addressing:

```python
# Configuration illustration only, not d0 implementation or selected policy.
from boto3 import Session
from botocore.config import Config

s3 = Session().client(
    "s3",
    endpoint_url="https://silo.example.invalid",
    region_name="us-east-1",
    verify="/path/to/approved-ca-bundle.pem",
    config=Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
    ),
)
```

[boto3 Session](https://docs.aws.amazon.com/boto3/latest/reference/core/session.html) · [boto3 configuration](https://docs.aws.amazon.com/boto3/latest/guide/configuration.html) · [botocore Config](https://botocore.amazonaws.com/v1/documentation/api/latest/reference/config.html)

The region string in this illustration is not a claim that SILO implements AWS regions. It is a signing/configuration input whose accepted value must be tested against the selected SILO endpoint. Path-style addressing avoids depending on bucket-derived virtual hosts; virtual-host addressing requires compatible DNS and certificate names. That is an integration implication, not a universal requirement to force path style.

The endpoint must be reachable from the process that uses it. A URL generated for a browser must also be reachable by that browser. An internal Compose/Kubernetes service name embedded in a presigned URL will not automatically work for an external user.

### 4.2 Credentials, expiration, and refresh

For static or already-obtained temporary credentials, boto3 accepts `aws_access_key_id`, `aws_secret_access_key`, and `aws_session_token` through a client, Session, environment, or shared files. AWS does not recommend hard-coding them in source. Temporary credentials require the session token. [boto3 credentials](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html)

Supplying a fixed credential triple to a client does not itself tell boto3 how to obtain a new Keycloak JWT or repeat SILO STS. Long-running work must use a credential provider that can refresh or recreate the client with fresh credentials before expiry. Retrying an S3 request with the same expired triple is not renewal.

AWS's built-in `role_arn` + `web_identity_token_file` provider reads the token file, caches credentials in memory, refreshes them, and does not write the temporary credentials to disk; clients created from the same Session share them. However, AWS describes its calls as calls to AWS STS. The profile documentation does not establish that simply pointing an S3 client at SILO redirects this STS provider to SILO. [AWS web-identity provider](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html#assume-role-with-web-identity-provider)

**Version-sensitive / validation required:** test the exact boto3/botocore pin for custom SILO STS endpoint selection, accepted `RoleArn`, token-file reload, XML response parsing, in-memory refresh, error handling, and behavior when the JWT expires before the STS credentials. If using a custom provider, test concurrent refresh and ensure refreshed clients share the intended credentials without leaking old credentials.

The general boto3 credential chain includes environment, web identity, shared files, container credentials, and EC2 instance metadata. **Integration implication:** accidental ambient credentials can make a test exercise the wrong identity or cause delays/failures outside AWS. Acceptance should identify the intended provider and test behavior with unrelated ambient sources absent.

### 4.3 Where long-lived credentials fit

SILO access keys provide API-key-like, non-expiring programmatic access and can be created for externally managed users, but they remain bounded by their parent and are revoked by deleting the key or parent. They avoid interactive token renewal, not secret management. Rotation procedure, storage, least privilege, and parent-account lifecycle are required. [SILO access keys](https://silo.pgsty.com/administration/identity-access-management/minio-user-management/#access-keys)

**Decision required:** whether each workload uses STS, a SILO access key, or another explicitly supported credential flow; how secrets enter the process; how rotation occurs without downtime; and how revocation is tested.

## 5. Buckets, private objects, CORS, and presigned URLs

### 5.1 Bucket initialization and private access

SILO policies deny actions/resources unless explicitly allowed. Bucket administration and object CRUD are different permissions; a runtime identity that only needs `GetObject`, `PutObject`, and `DeleteObject` should not automatically receive bucket creation, policy administration, lifecycle administration, or root access. Bucket-level actions and object-level actions also use different resource ARNs/prefix scopes. [SILO policy-based access control](https://silo.pgsty.com/administration/identity-access-management/policy-based-access-control/)

**Integration implication:** bucket initialization must be idempotent and distinguish “already owned/exists,” “name owned by someone else,” authorization failure, and transient unavailability. Concurrent initializers and retry behavior need a real test. Whether initialization is an administrator job or an application responsibility is unresolved.

Private-by-default authorization means unsigned/anonymous object access must be tested and expected to fail unless an explicit public policy is later chosen. A presigned URL can grant bounded access without making the bucket public.

### 5.2 CORS is not authorization

CORS lets browser code from one origin interact with resources in another. It controls browser cross-origin behavior through allowed origins, methods, headers, and related response headers. AWS explicitly notes that CORS does not replace ACL/policy authorization. Non-browser clients are not made safe or authorized by CORS. [Amazon S3 CORS](https://docs.aws.amazon.com/AmazonS3/latest/userguide/cors.html)

**Integration implication:** test both an allowed origin and a disallowed origin in an actual browser. Also test an authenticated cross-origin request and an unauthenticated direct request. A successful preflight alone does not prove the subsequent S3 operation is authorized. Exact production origins, methods, headers, exposed headers, and credentialed-browser requirements are d0 decisions.

### 5.3 Presigned URL capabilities

A presigned URL uses the permissions of the principal that generated it. It can be reused until expiration. With temporary credentials, AWS documents that the URL stops working when the credentials expire even if the requested URL expiry is later. A presigned upload to an existing key replaces that object unless versioning/retention changes the resulting behavior. [Amazon S3 presigned URLs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html) · [boto3 presigned URLs](https://docs.aws.amazon.com/boto3/latest/guide/s3-presigned-urls.html)

**Integration implication:** the effective URL lifetime is bounded by both requested expiry and signer credential expiry. Generating a URL with broad signer credentials delegates the operation allowed by that signature; it does not create a separate narrowly permissioned identity. Treat generated URLs as sensitive capabilities and avoid emitting them into ordinary logs, analytics, or error reports. Test HTTP method, key, content constraints where supported, expiry, revoked signer, and overwrite behavior.

**Decision required:** bucket naming/ownership, tenant/project key prefixes, private versus any public access, browser CORS policy, presign operations and maximum TTL, overwrite expectations, and whether URL generation occurs server-side or client-side.

## 6. Lifecycle, retention, and data protection

### 6.1 Versioning and deletion

With versioning enabled, overwrites create new versions and ordinary reads return the current version. Clients can explicitly address versions. Versioning protects against some accidental overwrite/deletion cases, but without Object Lock a sufficiently authorized client can still delete specific versions. [SILO versioning](https://silo.pgsty.com/administration/object-management/object-versioning/)

On a versioned bucket, a delete without a version ID creates a delete marker rather than necessarily destroying all prior object data. Acceptance tests must therefore state whether “deleted” means absent from ordinary `GET`, hidden by a delete marker, or physically purged across every version. Those are different contracts.

### 6.2 Object Lock

Object Lock requires versioning and must be enabled when the bucket is created; it cannot be enabled later on a bucket created without locking. Retention applies per object version. `GOVERNANCE` permits specially authorized bypass, requiring both `s3:BypassGovernanceRetention` and the bypass header. `COMPLIANCE` prevents mutation or shortening before expiry even for root. Legal holds are indefinite and bind all users until lifted by authorized permission. [SILO Object Lock](https://silo.pgsty.com/administration/object-management/object-retention/)

**Version-sensitive:** current SILO notes that `20261109` expanded Object Lock enforcement to bulk deletion, multi-pool versions, replicated purges, lifecycle delete-all rules, and batch jobs. All serving nodes must be upgraded for uniform enforcement. Earlier retention authorization fixes are also called out; upgrading cannot restore already overwritten data or retention. [SILO Object Lock](https://silo.pgsty.com/administration/object-management/object-retention/)

The historical compliance assessment mentioned on the SILO page applies to an evaluated historical upstream MinIO release and has **not** been independently re-certified for PGSTY SILO. Do not use it as a SILO compliance certification.

### 6.3 Lifecycle interaction

Expiration can target current objects, noncurrent versions, and delete markers. Active Object Lock/legal holds prevent protected physical deletion: current-version expiration can create a delete marker, while protected noncurrent versions expire only after retention ends or a hold is lifted. Lifecycle configuration itself requires separate permissions such as `s3:PutLifecycleConfiguration` and `s3:GetLifecycleConfiguration`. [SILO expiration](https://silo.pgsty.com/administration/object-management/create-lifecycle-management-expiration-rule/)

Current SILO notes that lifecycle-created delete markers and version purges do not replicate across bucket/site replication; if replication is later introduced, expiration rules need consideration on both source and target. This is version-sensitive behavior and not needed to infer single-node behavior. [SILO expiration behavior](https://silo.pgsty.com/administration/object-management/create-lifecycle-management-expiration-rule/)

**Decision required:** versioning default; retention mode and duration; legal-hold authorization; lifecycle for current/noncurrent versions and incomplete uploads; whether deletion means logical or physical; encryption at rest and key management; backup independence; capacity impact of retained versions; and compliance claims d0 is permitted to make.

## 7. Secrets and least privilege

### 7.1 Secret handling

- Keep SILO root, Keycloak client secrets, SILO access keys, STS secret/session values, JWTs, TLS private keys, and presigned URLs out of source, images, tickets, and routine logs. boto3 explicitly discourages hard-coded credentials. [boto3 credentials](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html)
- Use long, unique, random SILO root credentials, restrict them to administration that requires them, and rotate all server instances coherently. Do not use root for normal application CRUD. [SILO root guidance](https://silo.pgsty.com/administration/identity-access-management/minio-user-management/#minio-root-user)
- The Helm chart can consume an existing Secret containing `rootUser` and `rootPassword`; this avoids putting them directly in values but does not by itself provide encryption or rotation. [Chart secrets](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/README.md)
- Kubernetes Secret data is only base64-encoded by default, not encrypted. Kubernetes recommends encryption at rest, least-privilege RBAC, restricted Secret listing/watch access, and careful control over containers and host access. [Kubernetes Secret good practices](https://kubernetes.io/docs/concepts/security/secrets-good-practices/) · [Secret configuration](https://kubernetes.io/docs/concepts/configuration/secret/)
- A Compose secret/file or environment variable is a delivery mechanism, not automatically a managed vault. File permissions, process inspection, backups, crash reports, and orchestrator access remain relevant.

### 7.2 Policy separation

A useful threat model distinguishes at least:

1. **Provisioning identity:** creates/configures buckets, CORS, lifecycle, users, and policies only where required.
2. **Runtime object identity:** accesses only required buckets/prefixes and operations.
3. **Presigning identity:** may need only the operations it delegates.
4. **Human OIDC identity:** receives only its intended Console/object access through claim or RolePolicy.
5. **Keycloak administration identity:** if enabled, receives only the minimum reviewed user-validation privileges.

An inline session policy can narrow but cannot exceed the JWT-derived permissions; SILO access-key inline policies similarly narrow parent permissions. This supports least privilege but does not repair an over-privileged parent or RolePolicy. [SILO STS](https://silo.pgsty.com/developers/security-token-service/AssumeRoleWithWebIdentity/) · [SILO access keys](https://silo.pgsty.com/administration/identity-access-management/minio-user-management/#access-keys)

**Decision required:** secret manager and delivery, root custody, per-environment/per-service identities, policy resource boundaries, Keycloak Admin privileges, rotation frequency and overlap, emergency revocation, audit/log redaction, and backup-secret handling.

## 8. Real acceptance flows

These are acceptance requirements derived from the research, not evidence that a cluster was run for this report. Use unique disposable buckets/keys, never real user data, and redact secrets. Run the relevant cases against both Compose and Helm with the exact pinned images, TLS hostnames, Keycloak version, and boto3/botocore version.

### 8.1 Baseline signed CRUD

1. Start SILO and wait for the chosen health endpoint with a bounded timeout.
2. Separately run a bounded signed readiness operation; do not treat health alone as success.
3. Initialize the bucket with the provisioning identity and rerun initialization to verify idempotence.
4. With the runtime identity, upload non-empty binary content and metadata using boto3.
5. `HeadObject`/list as permitted and assert key, size, ETag only where its semantics are known, and metadata.
6. Download to a stream/file and compare length and a cryptographic digest with the original; do not only assert HTTP 200.
7. Overwrite with different content and read back to establish the selected versioning behavior.
8. Delete and verify ordinary `GetObject` fails with the expected not-found response. On versioned/locked buckets, additionally inspect versions/delete markers and assert the intended logical versus physical semantics.
9. Attempt an out-of-prefix key and a disallowed operation and require access denial.
10. Restart/recreate the service without volume-deletion flags, repeat upload/read, and verify a pre-restart object still reads correctly.

### 8.2 OIDC and STS

1. Complete real Console SSO for a permitted user and verify the redirect URI, issuer, and expected Console permissions.
2. Verify a user with no matching claim/policy receives no object permissions.
3. Obtain a Keycloak JWT through the selected flow; validate redacted claims and audience. Exchange it at the actual SILO STS endpoint.
4. Assert all four STS credential fields are present and use access key, secret key, **and session token** for the baseline CRUD flow.
5. For claim mode, test allowed policy values, unmatched/missing values, multiple values, and inline-policy narrowing. For RolePolicy mode, test the `RoleArn` and per-user policy variables if used.
6. Exercise a Keycloak service-account token if that workload model is supported and verify its roles cannot exceed intended SILO policy.
7. Use a short but operationally safe token/STS lifetime, run past expiry, and demonstrate automatic or explicitly managed refresh followed by successful CRUD. Test expired JWT, expired STS credentials, token-file replacement, and temporary Keycloak/SILO unavailability.
8. Revoke/disable the identity and measure when Console, STS, existing S3 credentials, and existing presigned URLs stop working. Include access-key deletion/parent deletion if long-lived keys are supported.

### 8.3 Private objects, CORS, and presigning

1. Require unsigned/anonymous `GET` and `PUT` to fail on a private bucket.
2. Require signed CRUD to succeed only within policy boundaries.
3. Generate presigned download and upload URLs, use them without SDK credentials, and verify exact bytes and target key.
4. Verify wrong method/key and out-of-policy operations fail; verify expiry and signer-credential expiry behavior.
5. Test overwrite behavior on an existing key and repeat on a versioned bucket if supported.
6. From an allowed browser origin, verify preflight and the actual operation; from a disallowed origin, verify the browser blocks as intended. Confirm CORS never turns an unauthorized direct request into an authorized one.
7. Verify externally consumed URLs contain the intended reachable HTTPS host and that its certificate is trusted by the browser and Python client.

### 8.4 Persistence, backup, and data protection

1. Record the volume/PVC identity before restart and prove it is unchanged afterward where that is the intended deployment behavior.
2. Verify ordinary Compose `down`/`up` persistence, and keep destructive `down -v` out of persistence tests except in an explicitly disposable environment.
3. Delete/recreate the Pod and verify data; separately test the documented Helm uninstall/reinstall behavior rather than assuming PVC retention.
4. Perform the chosen backup, restore into an isolated deployment, and run signed read/write/delete plus metadata/version checks. Record measured RPO/RTO.
5. If versioning/lifecycle/Object Lock are enabled, test delete markers, noncurrent expiration, governance bypass authorization, compliance/legal-hold denial, and cleanup expectations using short test retention where valid.
6. Verify backup artifacts and logs contain no unprotected root keys, client secrets, JWTs, session credentials, or presigned URLs.

**Release gate:** a green HTTP healthcheck, bucket listing, or upload alone is insufficient. The minimum meaningful proof is signed upload, byte-correct download, deletion with explicit version semantics, negative authorization checks, restart persistence, and—when STS is selected—successful operation across credential renewal.

## 9. Open d0 product decisions

This research does not resolve the following:

1. Exact supported SILO/chart/Keycloak/boto3 versions and upgrade policy.
2. Single-node-only scope versus any high-availability/distributed claim.
3. Compose and Helm exposure, ingress, DNS, certificate issuance/trust/rotation, and internal versus external endpoint configuration.
4. Volume/PVC capacity, StorageClass, reclaim behavior, backup consistency, off-site copies, RPO/RTO, and restore testing.
5. Claim-based policy versus RolePolicy and the trusted Keycloak claim/audience/redirect design.
6. Human user, Keycloak service-account + STS, and SILO access-key models for each application/workload.
7. JWT/STS TTLs, refresh ownership, concurrency behavior, revocation expectations, and optional Keycloak Admin API privileges.
8. Secret storage/injection/rotation and root/provisioning/runtime/presigning identity separation.
9. Bucket and prefix tenancy, initialization ownership, object-key constraints, overwrite semantics, and whether applications ever receive delete permission.
10. Private/public access, exact CORS origins/methods/headers, presigned operations/TTL, and externally reachable URL generation.
11. Versioning, logical versus physical deletion, lifecycle, Object Lock/legal hold, encryption at rest, key management, and any compliance claim.
12. Which acceptance cases are mandatory for every generated project and which belong to an extended production profile.

## 10. Primary source register

All sources below were consulted on 2026-12-03. Versioned SILO chart links intentionally use the current Server tag rather than a moving branch.

### SILO / PGSTY

- [Component versions and support boundaries](https://silo.pgsty.com/compatibility/versions/)
- [Helm chart README at `RELEASE.2026-11-12T00-00-00Z`](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/README.md)
- [Helm `values.yaml` at the same tag](https://raw.githubusercontent.com/pgsty/silo/RELEASE.2026-11-12T00-00-00Z/helm/silo/values.yaml)
- [Keycloak identity management guide](https://silo.pgsty.com/operations/external-iam/configure-keycloak-identity-management)
- [OIDC access management, claims, RolePolicy, and policy variables](https://silo.pgsty.com/administration/identity-access-management/oidc-access-management)
- [`AssumeRoleWithWebIdentity`](https://silo.pgsty.com/developers/security-token-service/AssumeRoleWithWebIdentity/)
- [Users, access keys, and root guidance](https://silo.pgsty.com/administration/identity-access-management/minio-user-management/)
- [Policy-based access control](https://silo.pgsty.com/administration/identity-access-management/policy-based-access-control/)
- [Healthcheck API and native probe](https://silo.pgsty.com/operations/monitoring/healthcheck-probe)
- [Bucket versioning](https://silo.pgsty.com/administration/object-management/object-versioning/)
- [Object Lock and retention](https://silo.pgsty.com/administration/object-management/object-retention/)
- [Automatic object expiration](https://silo.pgsty.com/administration/object-management/create-lifecycle-management-expiration-rule/)

### Keycloak

- [Server Administration Guide 26.8.2](https://www.keycloak.org/docs/26.8.2/server_admin/)
- [OIDC token and SAML assertion mappings](https://www.keycloak.org/docs/26.8.2/server_admin/#_protocol-mappers)
- [Client scopes](https://www.keycloak.org/docs/26.8.2/server_admin/#_client_scopes)
- [Using a service account](https://www.keycloak.org/docs/26.8.2/server_admin/#_service_accounts)
- [Audience support](https://www.keycloak.org/docs/26.8.2/server_admin/#audience-support)
- [Security threat mitigation](https://www.keycloak.org/docs/26.8.2/server_admin/#mitigating_security_threats)

### AWS boto3, botocore, and S3

- [boto3 1.44.18 credentials](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html)
- [boto3 1.44.18 configuration](https://docs.aws.amazon.com/boto3/latest/guide/configuration.html)
- [boto3 Session configuration and `endpoint_url`](https://docs.aws.amazon.com/boto3/latest/reference/core/session.html)
- [botocore 1.44.18 `Config`](https://botocore.amazonaws.com/v1/documentation/api/latest/reference/config.html)
- [botocore credential provider reference](https://botocore.amazonaws.com/v1/documentation/api/latest/reference/credentials.html)
- [boto3 presigned URLs](https://docs.aws.amazon.com/boto3/latest/guide/s3-presigned-urls.html)
- [Amazon S3 presigned URL identity and expiry](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html)
- [Amazon S3 CORS](https://docs.aws.amazon.com/AmazonS3/latest/userguide/cors.html)
- [Amazon S3 IAM and authorization overview](https://docs.aws.amazon.com/AmazonS3/latest/userguide/security-iam.html)

### Docker and Kubernetes

- [Docker volumes, lifecycle, and backup/restore](https://docs.docker.com/engine/storage/volumes/)
- [`docker compose down` volume behavior](https://docs.docker.com/reference/cli/docker/compose/down/)
- [Compose startup order and health dependencies](https://docs.docker.com/compose/how-tos/startup-order/)
- [Kubernetes Persistent Volumes](https://kubernetes.io/docs/concepts/storage/persistent-volumes/)
- [Kubernetes liveness, readiness, and startup probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/)
- [Kubernetes Secret good practices](https://kubernetes.io/docs/concepts/security/secrets-good-practices/)
- [Kubernetes Secrets](https://kubernetes.io/docs/concepts/configuration/secret/)
