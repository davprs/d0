# Accept the pruned repository before handoff

Every d0 configuration must pass module-conditional builds, tests, real Compose/Helm smoke flows, and production configuration audits before its repository is handed off. We chose shared Make entry points and ignored acceptance evidence so local generation and CI prove the same behavior without polluting deterministic source. This makes the pruned result—not the unpruned template—the compatibility boundary and prevents silent skips or partial handoffs.
