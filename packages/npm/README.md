# Agent Memory Kit for npm

Zero-dependency, cross-agent autonomous error memory at `~/.agent-memory/` with **0 idle token cost**. Coding agents can recall verified fixes after errors and save qualifying fixes for future work.

The npm package is `@osamakhan02/agent-memory-kit`. It requires Node.js 18 or newer and provides the `agent-memory` command.

## Quickstart

Use npx to run the CLI on demand.

```sh
npx --yes --package @osamakhan02/agent-memory-kit agent-memory sync
npx --yes --package @osamakhan02/agent-memory-kit agent-memory status
```

To keep `agent-memory` on your PATH, install it globally with npm.

```sh
npm install --global @osamakhan02/agent-memory-kit
agent-memory sync
agent-memory status
```

## Commands and flags

The Node and Python CLIs default to `help` when run without a command. The Bash installer accepts a positional command. The PowerShell installer uses `-Command <command>`. Both standalone installers default to `sync`.

| Command | Effect |
| --- | --- |
| `init` | Initialize `~/.agent-memory/` with a README, protocol, and global index and cases directory. Existing files are preserved. |
| `sync` | Initialize the store and refresh its `MEMORY_PROTOCOL.md`, `README.md`, and managed agent hook blocks. Existing `index.md` and `cases/*.md` files are preserved. |
| `status` | Show whether the store exists and report hook status for existing target files. |
| `uninstall` | Remove managed hook blocks. The local store is kept by default. |
| `help` | Print usage. Use `agent-memory help`, `bash scripts/install.sh help`, or `.\scripts\install.ps1 -Command help`. |

| Node, Python, and Bash | PowerShell | Applies to | Effect |
| --- | --- | --- | --- |
| `--path <config-file>` | `-ExtraPaths <path[]>` | `sync`, `status`, `uninstall` | Add to the default config targets. Repeat `--path` per file or pass an array to `-ExtraPaths`. |
| `--create-dirs` | `-CreateDirs` | `sync` | Create missing target parent directories. By default, `sync` skips targets whose parent directories are missing. |
| `--purge` | `-Purge` | `uninstall` | Recursively delete `~/.agent-memory/`, including all saved global and project cases. |
| `--help`, `-h` (Node and Python) | `-Command help` | Help | Print usage and exit successfully. |

The managed hook is enclosed by `<!-- AGENT-MEMORY:START -->` and `<!-- AGENT-MEMORY:END -->`.

## Default agent configuration targets

| Agent | Configuration file |
| --- | --- |
| OpenCode | `~/.config/opencode/AGENTS.md` |
| Gemini CLI | `~/.gemini/GEMINI.md` |
| Gemini CLI | `~/.gemini/AGENTS.md` |
| Gemini CLI | `~/.gemini/config/AGENTS.md` |
| Codex | `~/.codex/AGENTS.md` |
| Claude Code | `~/.claude/CLAUDE.md` |
| Pi | `~/.pi/agent/AGENTS.md` |
| Windsurf | `~/.codeium/windsurf/memories/global_rules.md` |

## Error-memory protocol v2

- **Recall on demand.** After an error, search the project and global indexes by tool, error code, or keyword before retrying or searching the web. Read the matching case file.
- **Four-column index.** Each `index.md` row follows `ID | Tool/Code | Keywords | Short Symptom`. New cases use collision-resistant `E-<4hex>` IDs such as `E-7f3a`. Lookup still accepts legacy IDs such as `E001`.
- **Objective logging threshold.** Log a verified fix after two or more failed attempts (`>= 2`), a config, dependency, flag, or environment change, a docs lookup or web search, or a user correction. Skip expected nonzero exits such as `rg` or `grep` exit `1` for no matches, one-off typos fixed immediately, transient network drops, API rate limits, and unverified guesses.
- **Self-healing cases.** Each case records `Env:`, a `Verify:` check, and an optional `Avoid:` note. If a recalled fix fails verification, solve it afresh, verify the new fix, and overwrite the case with the updated fix and environment.
- **Mandatory redaction.** Before writing, replace secrets and credentials with placeholders such as `<SECRET>` and `<TOKEN>`, and replace absolute local paths with `~` or `<REPO>`.
- **Scope routing.** Use `_global/` for OS, shell, CLI, tool, runtime, environment, sandbox, and scratch-folder issues. Use `<project-slug>/` for repository-specific cases. Derive the slug from the lowercase, hyphenated Git root basename or the current directory outside Git. For generic names such as `app` or `src`, use `<parent>-<basename>`.

The memory store uses local Markdown files. [Full protocol on GitHub](https://github.com/okhan02/agent-memory-kit/blob/main/templates/MEMORY_PROTOCOL.md)

## Project links

[GitHub repository and standalone quickstart](https://github.com/okhan02/agent-memory-kit) · [Python package instructions](https://github.com/okhan02/agent-memory-kit/tree/main/packages/python) · [Issues](https://github.com/okhan02/agent-memory-kit/issues)
