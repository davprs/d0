# Exhaustive valid-configuration acceptance

ADR 0018 narrows the required live-runtime set to runtime-representative configurations while preserving exhaustive offline acceptance for every valid selection.

Every dependency-valid module and finite variant selection has a canonical identity and must pass deterministic generation, positive and negative pruning checks, real Compose and Helm runtime flows, production audits, and applicable module and three-engine browser acceptance before a stable release. A reviewable expected-matrix manifest and exact versioned result aggregation prevent silent omissions; deterministic shards improve execution time without sampling, and flaky or resource-failed checks cannot be waived. Environment-value edge cases and arbitrary design customization use focused fixtures and per-project verification rather than infinite Cartesian expansion. We chose complete, attributable evidence over pairwise substitutes or generation-only acceptance.
