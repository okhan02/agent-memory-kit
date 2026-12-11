# `@osamakhan02/agent-memory-kit`

Autonomous, cross-agent error memory setup and sync CLI for `~/.agent-memory/`. Requires Node.js 18 or newer.

## Install and run

```sh
npm install --global @osamakhan02/agent-memory-kit
agent-memory sync
agent-memory status
```

Or use npx without a global install:

```sh
npx --yes --package @osamakhan02/agent-memory-kit agent-memory sync
```

## Commands

```text
agent-memory init [--path <config-file>]
agent-memory sync [--path <config-file>] [--create-dirs]
agent-memory status [--path <config-file>]
agent-memory uninstall [--path <config-file>] [--purge]
```

- `init` creates the memory store and preserves existing README, protocol, and index files.
- `sync` initializes the store and installs or refreshes the marked hook block.
- `status` reports the store and the state of existing target files.
- `uninstall` removes the managed block while retaining surrounding content. Add `--purge` to recursively delete all of `~/.agent-memory/`, including user-created cases.
- `--path <config-file>` adds an extra target; repeat it for multiple files. `~/` is expanded to the user's home directory.
- `--create-dirs` lets `sync` create missing target parent directories. Without it, those targets are skipped.

The default targets are `~/.config/opencode/AGENTS.md`, `~/.gemini/GEMINI.md`, `~/.gemini/AGENTS.md`, `~/.gemini/config/AGENTS.md`, `~/.codex/AGENTS.md`, `~/.claude/CLAUDE.md`, `~/.pi/agent/AGENTS.md`, and `~/.codeium/windsurf/memories/global_rules.md`.

See the [repository README](../../README.md) for full documentation and standalone installer instructions.
