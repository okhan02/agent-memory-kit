# `agent-error-memory-kit`

Python distribution for Agent Error Memory Kit. It installs the `agent-memory` command, which initializes a local `~/.agent-memory/` store and adds or removes a managed instruction block in supported coding-agent configuration files.

Requires Python 3.9 or newer. The package has no runtime dependencies.

## Install and run

Install with pip:

```sh
python -m pip install agent-error-memory-kit
agent-memory sync
agent-memory status
```

Run without a persistent install using uvx:

```sh
uvx --from agent-error-memory-kit agent-memory sync
uvx --from agent-error-memory-kit agent-memory status
```

## Commands and options

```text
agent-memory init [--path <config-file>] [--create-dirs] [--purge]
agent-memory sync [--path <config-file>] [--create-dirs] [--purge]
agent-memory status [--path <config-file>] [--create-dirs] [--purge]
agent-memory uninstall [--path <config-file>] [--create-dirs] [--purge]
```

The parser accepts these options for each command, but they have an effect only where applicable:

- `--path <config-file>` adds a target in addition to the default config files. Repeat it to add more targets. Paths beginning with `~/` are expanded.
- `--create-dirs` makes `sync` create missing parent directories. Otherwise, targets whose parent directory does not exist are skipped.
- `--purge` makes `uninstall` recursively delete the entire `~/.agent-memory/` store after removing hooks. This deletes user-created memory files too.

`init` creates the store and preserves existing README, protocol, and index files. `sync` initializes the store and installs or refreshes the managed hook block. `status` reports the store and existing target file states. `uninstall` removes the marked hook while retaining text outside the managed block.

The default targets are `~/.config/opencode/AGENTS.md`, `~/.gemini/GEMINI.md`, `~/.gemini/AGENTS.md`, `~/.gemini/config/AGENTS.md`, `~/.codex/AGENTS.md`, `~/.claude/CLAUDE.md`, `~/.pi/agent/AGENTS.md`, and `~/.codeium/windsurf/memories/global_rules.md`.

See the [repository README](../../README.md) for the full channel comparison, hook behavior, store layout, and release workflow.
