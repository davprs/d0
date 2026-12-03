# CLI-gated agent workflow

The coding-agent skill follows six ordered gates: preflight, approved planning, CLI-only atomic generation, optional user-owned design customization, complete repository verification, and final handoff. The agent never reimplements catalog or pruning behavior and cannot bypass failed checks. Post-generation design changes require a fresh full acceptance run, preserving one-way generation while allowing deliberate customization before delivery.
