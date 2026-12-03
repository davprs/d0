# Release-wide compatibility and staged expansion

A stable d0 release is one immutable compatibility unit: every bundled module is supported, and every dependency-valid pruning combination must pass acceptance before publication. Dependency updates and new modules change the coordinated catalog and evidence together, with no ignored release failures or automatic generated-project upgrades. Expansion proceeds one architectural axis at a time so the complete matrix remains a hard gate rather than a pairwise approximation.
