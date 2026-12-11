# Autonomous Error Memory (`~/.agent-memory/`)

Stores verified error-and-fix cases across coding agents so repeated failures are resolved via local lookup instead of trial-and-error.

- `_global/index.md` and `_global/cases/` — cross-project OS, shell, CLI, and runtime fixes.
- `<project-slug>/index.md` and `<project-slug>/cases/` — project-scoped fixes.
- `MEMORY_PROTOCOL.md` — rules for lazy recall, mandatory post-fix logging, deduplication, and case format.
