# Agent Error Memory Kit

Autonomous, cross-agent error memory for coding assistants. The kit installs a small instruction block in supported agent configuration files so agents can look up previously verified fixes before retrying a known error and record verified fixes for future work.

The memory store is local to the user account at `~/.agent-memory/`. It is not synchronized to a remote service by this kit.

## Supported agents and configuration files

By default, `sync` and `uninstall` inspect these user-level files. A file is only created by `sync` when its parent directory already exists, unless `--create-dirs` is supplied.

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

Use `--path <config-file>` to add an extra file to the default targets. The `--path` option can be supplied more than once in the npm and Python CLIs. The standalone shell installer accepts one `--path` value per occurrence; the PowerShell installer accepts one or more paths with `-ExtraPaths`.

## Install and quickstart

Choose one distribution channel. Each installs the same `agent-memory` commands and template hook.

### npm or npx

Install globally:

```sh
npm install --global @osamakhan02/agent-memory-kit
agent-memory sync
agent-memory status
```

Or run without a global installation:

```sh
npx --yes --package @osamakhan02/agent-memory-kit agent-memory sync
npx --yes --package @osamakhan02/agent-memory-kit agent-memory status
```

Requires Node.js 18 or newer.

### Python with pip or uvx

Install with pip:

```sh
python -m pip install agent-error-memory-kit
agent-memory sync
agent-memory status
```

Or run ephemerally with uvx:

```sh
uvx --from agent-error-memory-kit agent-memory sync
uvx --from agent-error-memory-kit agent-memory status
```

The Python distribution is named `agent-error-memory-kit`; its executable command is `agent-memory`. Python 3.9 or newer is required.

### Standalone installers

From a local checkout, run the shell installer on Linux/macOS or another Bash environment:

```sh
bash scripts/install.sh sync
bash scripts/install.sh status
```

In PowerShell, run:

```powershell
.\scripts\install.ps1 -Command sync
.\scripts\install.ps1 -Command status
```

Both standalone scripts default to `sync` when no command is provided. They fetch templates from the repository's `main` branch by default. Set `AGENT_MEMORY_REPO` to change the `owner/repository`, or `AGENT_MEMORY_REF` to change the branch, tag, or ref used to fetch templates.

## CLI reference

The npm and Python interfaces use the `agent-memory` command. The shell installer uses positional commands; the PowerShell installer uses `-Command`.

| Command | Effect |
| --- | --- |
| `init` | Create `~/.agent-memory/` and initialize its README, protocol, global cases directory, and global index. Existing README, protocol, and index files are preserved. Does not install hooks. |
| `sync` | Initialize the store and install/update the hook block in eligible default and extra config files. |
| `status` | Report whether the store exists and show hooked/plain status for existing default and extra target files. |
| `uninstall` | Remove the managed hook block from default and extra target files. |

The installed block is bounded by `<!-- AGENT-MEMORY:START -->` and `<!-- AGENT-MEMORY:END -->`. On sync, the CLI replaces any existing managed block and prepends the current template while retaining the surrounding file content. On uninstall, it removes the marked block and keeps the remaining content. Content outside those markers is not intentionally removed or rewritten.

Options supported by the npm and Python CLIs:

| Option | Behavior |
| --- | --- |
| `--path <config-file>` | Add a config file to the default target list. Repeat to add multiple files. `~/` paths are expanded to the user's home directory. |
| `--create-dirs` | With `sync`, create missing parent directories for target files. Without it, targets whose parent directory is missing are skipped. |
| `--purge` | With `uninstall`, recursively delete the entire `~/.agent-memory/` store after removing hooks. This permanently removes its contents, including user-created memory cases. |

Examples:

```sh
agent-memory init
agent-memory sync --path "~/my-agent/AGENTS.md" --create-dirs
agent-memory status --path "~/my-agent/AGENTS.md"
agent-memory uninstall --path "~/my-agent/AGENTS.md"
agent-memory uninstall --purge
```

For standalone scripts, the shell syntax is `bash scripts/install.sh <command> [--path <file>] [--create-dirs] [--purge]`. PowerShell uses `-Command`, `-ExtraPaths`, `-CreateDirs`, and `-Purge`, for example:

```powershell
.\scripts\install.ps1 -Command sync -ExtraPaths "$HOME\my-agent\AGENTS.md" -CreateDirs
.\scripts\install.ps1 -Command uninstall -Purge
```

## Memory store

The store is initialized at `~/.agent-memory/`:

```text
~/.agent-memory/
├── README.md
├── MEMORY_PROTOCOL.md
└── _global/
    ├── index.md
    └── cases/
```

The global index tracks cross-project environment, shell, CLI, and runtime fixes. The protocol also defines project-scoped stores at `~/.agent-memory/<project-slug>/` with an `index.md` and `cases/` directory. Entries are local Markdown files; this kit does not upload, merge, or sync the store between machines.

## Repository layout

```text
templates/                         Canonical hook and memory-store templates
packages/npm/                      npm package and bundled templates
packages/python/                   Python distribution and bundled templates
scripts/install.sh                 Standalone Bash installer
scripts/install.ps1                Standalone PowerShell installer
.github/workflows/release.yml      Tag-triggered build and GitHub Release workflow
```

`templates/` is the source of truth for the copies bundled with the npm and Python packages. The release workflow copies those templates into each package before building. See [CONTRIBUTING.md](CONTRIBUTING.md) before changing a template or preparing a release.

## Releases

Pushing a Git tag matching `v*` triggers `.github/workflows/release.yml`. The workflow checks out the tagged source, synchronizes the canonical templates into both packages, sets up Node.js 20 and Python 3.12, runs `npm pack` and `python -m build`, then creates or updates the corresponding GitHub Release with generated release notes, the npm tarball, Python distribution files, and both standalone installers. The workflow does not publish the packages to npm or PyPI.

## License

MIT. See [LICENSE](LICENSE).
