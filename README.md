# Agent Error Memory Kit

Zero-dependency, cross-agent autonomous error memory at `~/.agent-memory/` with **0 idle token cost**. Coding agents can recall verified fixes after errors and save qualifying fixes for future work.

## Quickstart

### npm or npx

Requires Node.js 18 or newer. Use npx to run the CLI on demand.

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

### Python with pip or uvx

Requires Python 3.9 or newer. Use pip to install the CLI in your Python environment.

```sh
python -m pip install agent-error-memory-kit
agent-memory sync
agent-memory status
```

Use uvx to run the CLI on demand.

```sh
uvx --from agent-error-memory-kit agent-memory sync
uvx --from agent-error-memory-kit agent-memory status
```

### Standalone Bash and PowerShell

From Bash, download the installer with curl and run it.

```bash
curl -fsSLo install-agent-memory.sh https://raw.githubusercontent.com/okhan02/agent-memory-kit/main/scripts/install.sh
bash ./install-agent-memory.sh sync
bash ./install-agent-memory.sh status
```

From PowerShell, download and run the PowerShell installer.

```powershell
Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/okhan02/agent-memory-kit/main/scripts/install.ps1' -OutFile 'install-agent-memory.ps1'
.\install-agent-memory.ps1 -Command sync
.\install-agent-memory.ps1 -Command status
```

From a checkout, use `bash scripts/install.sh` or `.\scripts\install.ps1`. Both standalone installers fetch templates from `main` by default. Set `AGENT_MEMORY_REPO` to change the `owner/repository` or `AGENT_MEMORY_REF` to select the branch, tag, or ref for template downloads.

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

## Repository and releases

The canonical protocol, hook, and memory-store README live in `templates/`. The npm and Python packages bundle copies in their respective package directories. The standalone installers live in `scripts/`. [GitHub repository](https://github.com/okhan02/agent-memory-kit) · [Contributing guide](https://github.com/okhan02/agent-memory-kit/blob/main/CONTRIBUTING.md)

Pushing a tag matching `v*` runs the release workflow. It checks the tag against both package versions and verifies that the packaged templates match the canonical copies. It builds the npm and Python distributions, attaches them and both standalone installers to a GitHub Release, then publishes to npm and PyPI using Trusted Publishing. [Release workflow](https://github.com/okhan02/agent-memory-kit/blob/main/.github/workflows/release.yml)

The kit is licensed under MIT. [License](https://github.com/okhan02/agent-memory-kit/blob/main/LICENSE)
