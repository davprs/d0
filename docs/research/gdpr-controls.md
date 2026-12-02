# Research: GDPR-oriented application and logging controls

- **Ticket:** [davprs/d0#6](https://github.com/davprs/d0/issues/6)
- **Parent map:** [davprs/d0#1](https://github.com/davprs/d0/issues/1)
- **Research date / sources accessed:** 2026-12-02
- **Status:** research only; no d0 product decision or implementation

## Executive answer

A web-project scaffold can provide a **privacy-oriented starting point**, not a compliance product. The useful boundary is:

- **Technical controls:** collect less by default, disable optional telemetry and non-essential trackers, allow-list log fields and recursively redact secrets/identifiers, make retention finite and configurable per data class, provide tested deletion/export/restriction hooks across registered stores, propagate deletion to processors, prevent deleted data from reappearing after backup restoration, and make consent state available to tag/script adapters.
- **Operational scaffolds:** seed a data-flow inventory and record-of-processing template, retention/deletion schedule, cookie register, data-subject-request runbook, backup/restore runbook, vendor/processor register, subprocessor-change record, security measures record, incident runbook, privacy notices, and DPIA/transfer screening checklists.
- **Human and legal work:** determine whether and how the GDPR and national ePrivacy rules apply; assign controller/processor roles and owners; choose purposes and lawful bases; decide actual retention periods and legal holds; assess risks and anonymization; verify identity and exceptions to rights requests; select and contract with processors; authorize subprocessors; assess international transfers; approve notices, consent UX, DPIAs, and breach decisions.

No generator can infer those facts or make an application “GDPR compliant.” Article 5(2) makes the controller accountable, Article 24 requires it to implement and review appropriate measures, and Article 25 makes the measures depend on the processing context, risks, state of the art, and cost. The EDPB expressly says the controller remains accountable for defaults even when using off-the-shelf software. [S1, arts. 5(2), 24, 25; S2, paras. 41–44]

For d0’s on-prem-oriented context, a reasonable **candidate** default is no remote analytics, crash reporting, or other telemetry until deliberately configured. Self-hosting does not eliminate personal-data processing or vendor questions: email, identity, support, monitoring, backup, and other integrations still need to be inventoried.

## How to read the recommendations below

“Default” below means a conservative engineering starting point to review, not a statutory period or a d0 decision. The GDPR is purpose- and risk-based. The EDPB says storage must be limited to what is necessary for the purpose and calls for systematic deletion or anonymization; it does not prescribe one EU-wide number of days for application logs, backups, or consent. [S1, arts. 5(1)(c), 5(1)(e), 25(2); S2, paras. 48–54, 80–82]

## 1. Data inventory and lifecycle metadata

### Controls a scaffold can reasonably provide

1. **A versioned, machine-readable inventory plus a human-readable view.** Seed entries for the database, object/file storage, caches, queues, search indexes, application/access/security/debug logs, backups, consent records, support exports, and every enabled integration. Do not assume the initial list is complete.
2. **Per-activity fields:** stable ID and owner; controller/processor role; purpose; lawful-basis field marked for human completion; data-subject and data categories; source; storage location/region; recipients; access roles; retention period or objective criterion; deletion/anonymization method; export/deletion adapter; backup coverage; transfer mechanism; security-measure reference; and review date.
3. **Per-store metadata:** subject identifier strategy, data class, purpose IDs, TTL/erasure policy ID, export/deletion capability, downstream recipients, and an explicit `manual`/`unsupported` state where automation is unavailable. A missing declaration should produce a warning, not silently mean “no personal data.”
4. **Data-flow documentation:** collection → processing → copies → recipients → archival → deletion. Include derived data and temporary copies. CNIL recommends representing the data lifecycle and flows from collection to erasure, while the EDPB calls out temporary copies, backups, and logs. [S2, para. 82; S6, sheet 5]
5. **Change-review hooks:** flag a new storage adapter, external destination, data class without an owner/purpose, or missing retention policy for review. Automation can detect configuration drift; it cannot establish the real processing purpose, lawful basis, or completeness of the inventory.

The Article 30 record of processing activities (RoPA) is related but not identical to a field inventory. CNIL distinguishes controller and processor records and lists actors, purposes, categories, recipients, transfers, erasure periods, and general security measures. A processor-view template also needs the processor’s and each controller’s identity/contact details (plus representatives/DPOs where applicable) and the categories of processing performed for each controller. The under-250-employee exception is narrow; a scaffold should not assume it applies. [S1, art. 30(1)–(2), 30(5); S7]

### Human/organizational input required

Owners must interview teams and verify reality, determine roles and purposes, select lawful bases, identify recipients and transfers, set retention, and review changes. A generated inventory or RoPA is evidence to maintain, not proof that processing is lawful. [S7]

## 2. Logging: minimization, redaction, protection, and disposal

### Candidate privacy-by-default behavior

| Area | Conservative scaffold starting point | Important limitation |
|---|---|---|
| Production verbosity | `info`; `debug`/`trace` off; debug capture separately enabled, time-boxed, and access-controlled | Security requirements may require particular events; do not disable necessary security logging |
| HTTP events | Allow-list timestamp, event, service/version, request/correlation ID, method, route template, status, duration | Do not emit raw URLs by default: query strings and fragments can contain identifiers/secrets |
| Payloads | Request/response bodies, headers, cookies, session values, and full error objects off by default | If an approved event needs a field, add it explicitly and test its classification |
| Direct identifiers | Omit names, email addresses, user IDs, IP addresses, and session IDs unless a documented event purpose needs them | Hashing/truncation is not automatically anonymization; pseudonymous data remains within the GDPR |
| Recursive redaction | Case-insensitive handling of nested keys such as `password`, `authorization`, `proxy-authorization`, `cookie`, `set-cookie`, tokens, API keys, secrets, and connection strings; apply before every sink | A deny-list cannot catch every personal-data value or free-text payload; allow-listing and payload exclusion remain primary |
| Events | Security/audit events record action, result, actor role, and safe correlation metadata without recording the underlying payload | Audit logs themselves need minimization, access control, and retention |
| Sinks | Local/self-hosted sink by default; no third-party log exporter until configured and inventoried | Log aggregation and error-tracking providers may be processors and destinations of transfers |
| Protection | Structured output, bounded fields, restricted read access, transport protection, tamper detection where appropriate, and alerts if logging stops | “Immutable” storage does not remove erasure/retention duties or justify indefinite retention |
| Retention | Illustrative only: 30 days for ordinary application/access logs; 7 days for an explicitly enabled temporary debug capture; separate documented policy for security/audit logs | Neither number is prescribed by the GDPR; the owner must justify, shorten, lengthen, or legally hold by purpose and risk |

OWASP recommends not directly logging credentials, session identifiers, access tokens, sensitive personal data, connection strings, keys, payment data, or illegal/opted-out data; it also calls for special treatment of other personal data and for controls over log access and disposal. It warns that temporary debug logs, copies, extracts, and backups need the same retention discipline. [S8, “Data to exclude,” “Customizable logging,” “Protection,” “Disposal of logs”]

The 30/7-day values above are deliberately labeled **planning examples**, not legal safe harbors. CNIL’s developer guide gives six months only as an *example* of a log-data shelf life, alongside very different examples for other processing. The EDPB instead requires purpose-based justification and systematic enforcement. A scaffold must not turn either the 30/7-day suggestion or CNIL’s example into a universal compliance claim. [S2, paras. 52–53, 82; S6, sheet 14]

### Verification hooks

- Fixtures containing canary passwords, tokens, cookies, emails, IPs, request-body values, and nested/case-variant keys; assert they do not reach any configured sink, exception reporter, or CI output.
- Test raw query strings, serialized errors, and third-party middleware, not just the application’s main logger.
- Test log-read authorization, sink configuration, finite expiry of debug/application/security logs and their copies, and safe behavior when deletion fails.
- Periodically review actual sampled fields with the owner; redaction tests do not prove that production logging is necessary.

These are technical recommendations derived from data minimization, storage limitation, and security obligations, not a statement that one logging configuration fits every deployment. [S1, arts. 5, 25, 32; S8]

## 3. Configurable retention and deletion schedules

A scaffold can provide a **single policy model with per-class overrides**, rather than one global TTL:

- Separate policies for primary records, sessions, exports, application/access/debug/security logs, consent evidence, queues, caches, analytics, support data, archives, and backups.
- Require each policy to name its purpose, owner, event that starts the clock, duration or objective criterion, action (`delete`, `anonymize`, `archive`, or `manual review`), downstream scope, and approved legal-hold process.
- Disallow an accidental infinite/`null` production default. If an indefinite value is supported for exceptional cases, require an explicit override and documented human review; do not label it compliant.
- Supply scheduled, idempotent enforcement with dry-run, bounded batches, retries, failure alerts, and minimal result metadata. Reports should count records and identify stores/statuses, not copy personal data into another log.
- Apply the same policy engine to erasure and routine expiry where practical; CNIL explicitly suggests shared implementation for homogeneous behavior. Distinguish active storage, restricted intermediate archives, and final deletion/archiving. [S6, sheets 13–14]
- Test expired/unexpired boundaries, timezone/clock behavior, retries, legal holds, restored backups, orphan copies, and every registered sink. The EDPB recommends automated deletion, enforcement, and testing of retention procedures. [S2, para. 82 and example following it]

The organization must choose and justify periods against real purposes, limitation periods, statutory duties, security needs, and data-subject expectations. Anonymization requires a separate re-identification-risk assessment; merely removing a name or hashing an identifier is insufficient. [S1, arts. 4(5), 5(1)(e), 17(3); S2, paras. 52–54, 80–82]

## 4. Access, export, erasure, and restriction hooks

### Technical hooks

A scaffold can offer adapter contracts and an orchestration runbook rather than a dangerous one-click “delete everything” button:

1. **Registry and subject mapping:** every registered store declares whether it can locate, export, erase, anonymize, restrict, or only manually process a subject. Support stable internal subject keys and aliases; do not treat an email address as universally safe identification.
2. **Authenticated workflow:** request authentication/authorization, identity-verification handoff, request ID, timestamps, owner, status, retries, and an audit trail with minimal metadata. CNIL specifically calls for secure authentication and tracing rights-affecting operations. [S6, sheet 13]
3. **Access/export:** gather across registered stores; return a versioned manifest, schema and readable JSON/CSV plus original files where applicable; exclude credentials, secrets, other people’s data, and data whose disclosure is not required. Deliver through an authenticated, expiring channel rather than a permanent public URL.
4. **Portability distinction:** an access export is not always the same as an Article 20 portability package. Article 20 applies to data processed automatically on consent or contract and concerns data provided by the person; its format is structured, commonly used and machine-readable, with direct transmission where technically feasible. Keep separate workflow types. [S1, arts. 15(3), 20]
5. **Erasure/restriction:** per-store preflight/dry run, approved execution, idempotent deletion or restriction, downstream processor notification, retries, and a result matrix (`deleted`, `anonymized`, `restricted`, `retained—approved reason`, `manual action`, `failed`). Never record a false global success when one store failed.
6. **Coverage and resurrection prevention:** include replicas, object storage, caches, queues, search indexes, analytics, support tools, exports, and backups. Maintain a minimal suppression/tombstone mechanism so restoration or resynchronization cannot silently recreate erased records or revoked choices. Treat that mechanism itself as potentially personal data with its own purpose and retention.
7. **Human review:** route identity doubts, exceptions, third-party rights, legal holds, and partial failures to an owner. Self-service rights features can reduce operational effort, but CNIL notes that implementing them wholly in the application is not itself mandatory. [S6, sheet 13]

### Legal/operational limits

Articles 12–22 define different rights and conditions; they do not create an unconditional delete/export-everything rule. Article 12(3) generally sets a one-month response framework with a conditional extension, Article 17(3) contains erasure exceptions, and other provisions address recipients and third-party rights. The runbook must therefore include deadline tracking and human decisions, not just a worker job. [S1, arts. 12–22]

CNIL gives directly relevant implementation guidance: exports in a standard machine-readable format, notification of processors for erasure, and either erasure in backups or an alternative that does not restore erased data. [S6, sheet 13]

## 5. Consent and cookie guidance

### Technical defaults a scaffold can offer

- No analytics, advertising, embedded third-party trackers, or remote tag manager by default. Necessary application storage should be separated from optional purposes.
- A purpose/category registry and adapter gate: non-essential scripts, pixels, SDKs, and terminal storage/access do not run before an affirmative choice; rejection leaves them off; withdrawal stops future consent-based processing and updates the adapters. Withdrawal does not retroactively affect the lawfulness of processing already based on consent. [S1, art. 7(3)]
- No pre-ticked boxes, bundled terms acceptance, scrolling-as-consent, or ambiguous continued-use signals. These follow the EDPB’s explanation of a clear affirmative act. [S3, paras. 75–85]
- A visible, equally easy refusal/withdrawal path in the same electronic interface where appropriate. Article 7(3) and EDPB paragraphs 113–116 require withdrawal to be as easy as giving consent. [S1, art. 7(3); S3]
- A minimal consent-evidence record: subject/session link as necessary, purposes, action/status, timestamp, notice/banner version, workflow version, and withdrawal history. EDPB paragraph 106 warns that proof must not itself cause excessive additional processing; paragraphs 107–108 call for evidence of what was shown and how consent was obtained. [S3, paras. 103–110]
- A cookie/tracker register: name or technology, provider, purpose/category, necessity justification, data accessed, lifetime, first/third party, destination, and link to the relevant notice and configuration.
- Automated browser checks that optional endpoints are not called and optional cookies/local storage are not set before acceptance, after rejection, or after withdrawal. A banner that merely appears is not evidence that the underlying behavior is correct.

### Legal guidance and jurisdiction boundary

The terminal storage/access rule originates in **ePrivacy Directive Article 5(3)**, as implemented nationally, not simply from adding a GDPR banner. It requires informed consent except for the narrowly described communication/strictly-necessary cases; GDPR consent standards apply where consent is used. CNIL expressly warns that analytics/cookie practice can vary nationally. [S4, art. 5(3); S6, sheet 16]

Do not hard-code one EU-wide consent age or cookie duration. The EDPB says the GDPR has no specific consent time limit and recommends context-appropriate refresh. CNIL’s conditional audience-measurement exemption includes a 13-month tracker limit, but that is jurisdiction- and use-case-specific guidance, not a general EU GDPR cookie TTL or permission to treat all analytics as necessary. [S3, paras. 110–111; S6, sheet 16]

Owners/legal reviewers must decide whether consent is the correct GDPR lawful basis, whether each tracker is genuinely strictly necessary, how national rules apply, whether an analytics exemption is available, and what the notices say. Consent is only one Article 6 basis and is not a cure for unnecessary processing. [S1, arts. 5–7; S3]

## 6. Backups and restoration

A scaffold can provide:

- A backup inventory linked to the data inventory: content/data classes, provider and location, schedule, encryption/key ownership, access roles, expiry, legal holds, restore owner, RPO/RTO, and deletion-request handling.
- Finite backup generations and configurable expiry, restricted restore privileges, protected transport/storage, monitoring, and deletion of exports/copies on the same schedule.
- Documented, tested restoration. Article 32(1)(c) calls for timely restoration after an incident and Article 32(1)(d) for regular testing/assessment of measures; these are risk-based security requirements, not permission to retain every backup indefinitely. [S1, art. 32]
- An erasure strategy chosen for the actual backup system: supported selective deletion/expiry, or restricted backups that naturally expire combined with a minimal deletion/suppression journal replayed **before restored data returns to service**. Revoked consent and retention expiries also need replay where relevant.
- Restore drills that prove expired or erased records do not reappear, and that a restore does not silently resurrect old vendor exports or debug files.

CNIL expressly proposes backup erasure or an alternative that prevents erased data from being restored. The suppression-journal pattern above is an engineering way to satisfy that guidance, not a claim that backups may always be excluded from erasure. The feasibility, delay, exceptions, and restricted handling pending backup expiry require an approved organizational policy. [S6, sheet 13; S1, arts. 5(1)(e), 17, 32]

## 7. Processors and subprocessors

A scaffold can seed a **processor/subprocessor register and change workflow**, including:

- Legal entity and role; service/purpose; systems and data categories; controller/processor relationship; processing and storage locations; subprocessors; contract/DPA reference; authorization mode/date; safeguards and review evidence; transfer mechanism; retention/deletion commitments; incident and rights-request contacts; owner and next review.
- Configuration that enumerates enabled external sinks and deployment integrations, with a review warning when the register and deployed configuration differ.
- Templates for onboarding, general/specific authorization, intended-change notice, objection decision, offboarding, deletion certification, and a public/private subprocessor list where one is needed.

This is not mere bookkeeping. Article 28(2) requires prior specific or general written authorization and, for general authorization, notice of intended additions/replacements with an opportunity to object. Article 28(4) flows data-protection obligations down the chain and keeps the initial processor liable. EDPB final Guidelines 07/2020 paragraphs 152–160 call for locations, activities and safeguards in the intended-subprocessor list and describe the written authorization/change process. [S1, art. 28; S5, paras. 151–160]

Only the organization can classify each provider, perform due diligence, negotiate Article 28 terms, grant/refuse authorization, assess transfers under Chapter V, and verify that contractual safeguards operate in practice. A dependency scan cannot decide whether a provider processes personal data on the controller’s behalf. [S1, arts. 28, 44–49; S5]

## 8. Operational documents worth scaffolding

Templates should contain owner, applicability, review cadence, evidence links, and an explicit “draft—not legal approval” state.

| Document/template | What the scaffold can seed | Organizational/legal decision that remains | Primary basis |
|---|---|---|---|
| Data-flow inventory and RoPA | Activities, stores, fields, recipients, transfers, retention, security and owners | Verify reality, roles, purposes, completeness; maintain separate controller/processor views | GDPR art. 30; [S7] |
| Privacy notices | Placeholders for identity/contact, purposes, basis, recipients, transfers, retention, rights, complaint route and source | Approve truthful notices and Art. 13 vs. 14 timing/content | GDPR arts. 12–14 |
| Retention/deletion schedule | Per-data-class trigger, period/criterion, action, hold, owner and enforcement evidence | Set and justify each period, archival basis and legal holds | GDPR art. 5(1)(e); [S2] |
| Rights-request runbook | Intake, authentication handoff, deadlines, locate/export/erase/restrict adapters, processor notices, partial failure and appeal/escalation | Verify identity proportionately; assess right, scope and exceptions; communicate result | GDPR arts. 12–22; [S6, sheet 13] |
| Cookie/tracker register and consent decision record | Inventory, necessity category, banner/gating configuration, evidence schema and withdrawal tests | Apply national ePrivacy implementation; choose basis and necessity/exemption; approve UX/copy | ePrivacy art. 5(3); GDPR arts. 6–7; [S3, S4] |
| Backup/restore runbook | Inventory, encryption/access, expiry, restore tests, deletion/suppression replay and RPO/RTO | Approve risk, feasibility, retention and incident trade-offs | GDPR art. 32; [S6, sheet 13] |
| Processor and subprocessor register | Vendors, purposes, locations, contracts, authorizations, changes, safeguards and reviews | Due diligence, contracting, authorization/objection and transfer assessment | GDPR arts. 28, 44–49; [S5] |
| Technical and organizational measures record | Logging, access, encryption, retention, testing and ownership evidence | Select risk-appropriate measures and review effectiveness | GDPR arts. 24, 32 |
| Incident/breach runbook | Detection, triage, evidence, processor escalation, decision log and notification templates | Assess risk, roles, supervisory/data-subject notification and timing | GDPR arts. 33–34 |
| DPIA and transfer screening checklists | Trigger questions, data flows, risk/mitigation and approval placeholders | Decide whether a DPIA/consultation/transfer mechanism is required and approve it | GDPR arts. 35–36, 44–49 |

Not every project needs the same artifact or formal approval path. The scaffold should guide the screening and record the decision rather than automatically marking items “not applicable.”

## 9. Suggested acceptance checks for any future implementation

These are research findings, not an implementation plan:

1. **No silent external processing:** a fresh generated app makes no analytics/telemetry/third-party logging calls until configured.
2. **Redaction:** canary secrets and personal-data fixtures never appear in logs, exception reports, traces, CI artifacts, or exported debug bundles.
3. **Finite lifecycle:** each declared data class has an owner, purpose, period/criterion, enforcement action, and tested downstream behavior; temporary debug data expires.
4. **Rights coverage:** a synthetic subject can be located across all sample adapters; export is authenticated and machine-readable where applicable; partial deletion failure is visible; retries are idempotent.
5. **Restore safety:** a backup restoration drill cannot resurrect an erased subject or withdrawn optional processing choice.
6. **Consent behavior:** browser tests prove optional technologies stay off before consent, after refusal, and after withdrawal; proof records are sufficient but minimized.
7. **Vendor drift:** adding an enabled external sink creates a review item; it never creates automatic vendor approval or a completed RoPA entry presented as fact.
8. **Honest documentation:** generated pages describe controls and unresolved decisions, with no “GDPR compliant,” “certified,” or “safe harbor by default” wording.

## 10. Newly surfaced questions for the parent map

1. Which first-party stores and optional integrations should the scaffold inventory initially, and what tenancy/subject-key model must rights hooks support?
2. Are generated projects expected to be controllers, processors, or both, and which deployment jurisdictions/national cookie rules are in scope?
3. Should the conservative log starting values be 30 days for ordinary logs and 7 days for exceptional debug capture, or do target security/operations use cases justify another reviewed baseline? What separate security/audit period is needed?
4. Which rights operations should be self-service, admin-assisted, or manual, and who owns identity verification, exception decisions, deadlines, and partial failures?
5. What backup technology and expiry/selective-deletion capabilities can be assumed? Can restore-time suppression replay be tested in every supported deployment?
6. Is consent tooling limited to an adapter plus guidance, or is a complete consent manager intended? Which trackers, if any, are actually necessary?
7. Who approves and maintains privacy notices, RoPA entries, retention schedules, vendor reviews, and incident decisions after generation?
8. Which processing locations, international transfers, special-category data, children’s data, employee monitoring, or regulated-sector constraints need explicit warnings?

## Sources

All sources were accessed on **2026-12-02**. Legal citations use the official text or issuer guidance; OWASP is used only for security engineering guidance, not as legal authority.

- **[S1] European Union, Regulation (EU) 2016/679 (GDPR), official text.** Relevant provisions: arts. 4–7, 12–22, 24–25, 28, 30, 32–36, 44–49. [EUR-Lex ELI](https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng); [consolidated HTML](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:02016R0679-20160504); [official PDF](https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=CELEX:32016R0679).
- **[S2] EDPB, Guidelines 4/2019 on Article 25 Data Protection by Design and by Default, version 2.0 (adopted 2020-10-20).** Especially paras. 41–54 (defaults, minimization and purpose-based retention), 80–82 (storage limitation, backups/logs, automation and testing). [Official PDF](https://www.edpb.europa.eu/sites/default/files/files/file1/edpb_guidelines_201904_dataprotection_by_design_and_by_default_v2.0_en.pdf).
- **[S3] EDPB, Guidelines 05/2020 on consent under Regulation 2016/679, version 1.1 (2020-05-04).** Especially paras. 75–85 (affirmative action), 103–111 (proof, minimization and duration), 113–117 (withdrawal). [Document page](https://www.edpb.europa.eu/our-work-tools/our-documents/guidelines/edpb-guidelines-052020-consent-under-regulation-2016679_en); [official PDF](https://www.edpb.europa.eu/system/files/documents/files/file1/edpb_guidelines_202005_consent_en.pdf).
- **[S4] European Union, Directive 2002/58/EC as amended (ePrivacy Directive), art. 5(3).** Terminal storage/access, information/consent and strictly necessary exceptions; national implementation remains relevant. [Consolidated official text, 2009-12-19](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:02002L0058-20091219).
- **[S5] EDPB, Guidelines 07/2020 on the concepts of controller and processor in the GDPR, final version (2021-07-07).** Especially paras. 151–160 on subprocessors. [Document page](https://www.edpb.europa.eu/documents/guideline/guidelines-072020-on-the-concepts-of-controller-and-processor-in-the-gdpr_en); [official final PDF](https://www.edpb.europa.eu/system/files/documents/2023-10/EDPB_guidelines_202007_controllerprocessor_final_en.pdf).
- **[S6] CNIL, GDPR developer’s guide.** [Overview](https://www.cnil.fr/en/gdpr-developers-guide); [sheet 5, architecture/data lifecycle](https://www.cnil.fr/en/sheet-ndeg5-make-informed-choice-architecture); [sheet 13, rights, processor notification and backups](https://www.cnil.fr/en/sheet-ndeg13-prepare-exercise-peoples-rights); [sheet 14, purpose-based retention and examples](https://www.cnil.fr/en/sheet-ndeg14-define-data-retention-period); [sheet 16, analytics, consent and national variation](https://www.cnil.fr/en/sheet-ndeg16-use-analytics-your-websites-and-applications).
- **[S7] CNIL, Record of processing activities.** Article 30 fields, controller/processor distinction, limited small-organization exception, updating and template. [Official guidance](https://www.cnil.fr/en/gdpr-toolkit/record-processing-activities).
- **[S8] OWASP Cheat Sheet Series, Logging Cheat Sheet.** “Data to exclude,” “Customizable logging,” “Protection,” and “Disposal of logs.” [Official project guidance](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html).
