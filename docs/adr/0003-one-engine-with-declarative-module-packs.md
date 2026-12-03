# One engine with declarative module packs

d0 uses one self-contained Python engine behind thin CLI and coding-agent interfaces, with declarative non-executable module packs describing features and their artifacts. We chose this over separate agent logic, generator inheritance, or arbitrary template hooks so dependency resolution, structured composition, complete pruning, and deterministic acceptance remain testable through one small public interface. Every d0 release bundles its catalog, schemas, packs, and locks, making the release—not a remote template checkout—the compatibility unit.
