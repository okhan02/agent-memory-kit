# Autonomous Error Memory (`~/.agent-memory/`)

Stores verified, redacted error-and-fix cases across coding agents so repeated failures are resolved via local lookup instead of trial-and-error.

- `_global/index.md` and `_global/cases/` — cross-project OS, shell, CLI, runtime, and sandbox fixes.
- `<project-slug>/index.md` and `<project-slug>/cases/` — repo-specific fixes.
- `MEMORY_PROTOCOL.md` — rules for event-driven recall, end-of-task logging, untrusted-data guardrails, secret/PII redaction, collision-checked IDs (`E-<4hex>`), and environment-aware self-healing.

## Index Format
`ID | Tool/Code | Keywords | Short Symptom`

Example:
`E-7f3a | gh:unknown-field | gh, json, repo-list | gh repo list rejects homepage field (use homepageUrl)`
