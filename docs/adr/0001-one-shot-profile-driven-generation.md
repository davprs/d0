# One-shot profile-driven generation

d0 uses a strict, versioned Project Profile and release-owned dependency catalog to materialize, prune, validate, and test a repository before handing it to the user. We chose this one-way subtraction model instead of ongoing scaffold maintenance so users can freely own and modify the result while d0 can still guarantee deterministic output and complete removal of unused artifacts. Dedicated infrastructure and dependency-closure pruning make feature removal safe without turning d0 into an upgrade or migration tool.
