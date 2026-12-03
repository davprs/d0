<!-- SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Security policy

## Supported versions

Development `0.x` releases, prereleases, research branches, and prototype branches are unsupported. After the first stable release, routine fixes target only the **latest stable minor** line. Older exact releases remain reproducible but may contain known vulnerabilities; release notes and advisories identify affected versions and required action.

No generated-project migration or automatic post-handoff remediation is promised. Generated-application operators own their source, dependencies, configuration, secrets, and vulnerability response after handoff.

## Report privately

Report suspected vulnerabilities through [GitHub private vulnerability reporting](https://github.com/davprs/d0/security/advisories/new). Do not open a public issue, publish exploit details, or include secrets in a report.

Include the affected d0 version or branch, impact, reproduction steps, and suggested scope where known. Reports about generated output should identify the relevant Project Profile modules without disclosing private application data.

Maintainers use private advisories for triage and coordinated fixes. A GHSA and CVE may be requested when appropriate. Reporter credit requires consent. No fixed acknowledgement, remediation, or disclosure SLA is promised.

## Release response

Generator/catalog defects are fixed in a new d0 release when within scope. Compromised artifacts are documented and yanked or revoked rather than overwritten. Tags and versions are never reused, and existing generated repositories are not silently modified.
