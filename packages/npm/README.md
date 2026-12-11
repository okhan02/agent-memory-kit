# Agent Memory Kit

`@osamakhan02/agent-memory-kit` is a zero-dependency CLI that sets up a local error-memory store and connects it to supported coding-agent configuration files. Agents can look up previously verified fixes before retrying known errors and record new verified fixes for future work.

The store lives at `~/.agent-memory/`. It stays on your computer; this package does not send it to a remote service. There is no background process or idle token cost.

Requires Node.js 18 or newer.

## Quickstart

Run with `npx` without installing globally:

```sh
npx --yes @osamakhan02/agent-memory-kit@latest sync
npx --yes @osamakhan02/agent-memory-kit@latest status
```

Or install the CLI globally:

```sh
npm i -g @osamakhan02/agent-memory-kit
agent-memory sync
agent-memory status
```

By default, `sync` updates target files whose parent directories already exist. Add `--create-dirs` if you want it to create missing parent directories.

## Commands

```text
agent-memory init
agent-memory sync [--path <config-file>] [--create-dirs]
agent-memory status [--path <config-file>]
agent-memory uninstall [--path <config-file>] [--purge]
```

| Command | What it does |
| --- | --- |
| `init` | Creates the memory store structure and starter files. Existing README, protocol, and global index files are preserved. Does not change agent configuration files. |
| `sync` | Initializes the store, then installs or refreshes the managed hook in the default targets and any extra paths. |
| `status` | Reports whether the store exists and shows hook status for existing default and extra target files. |
| `uninstall` | Removes the managed hook from default and extra target files. Add `--purge` to also recursively delete the entire `~/.agent-memory/` store, including user-created cases. |

### Flags

| Flag | Applies to | Behavior |
| --- | --- | --- |
| `--path <config-file>` | `sync`, `status`, `uninstall` | Adds a configuration file to the default targets. Repeat the flag for multiple files. Paths beginning with `~/` or `~\\` are expanded to your home directory. |
| `--create-dirs` | `sync` | Creates missing parent directories for target files. Without it, targets whose parent directory is missing are skipped. |
| `--purge` | `uninstall` | Recursively deletes all of `~/.agent-memory/`, including project and global cases. Use only if you intend to remove the complete store. |

## Default agent configuration targets

`sync`, `status`, and `uninstall` use these user-level files by default:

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

The hook is enclosed by `<!-- AGENT-MEMORY:START -->` and `<!-- AGENT-MEMORY:END -->`. Each `sync` replaces the existing managed block with the current template, then places it before the remaining file content. Repeating `sync` does not accumulate duplicate managed blocks. `uninstall` removes the marked block and retains the surrounding content.

## Memory store layout

```text
~/.agent-memory/
├── README.md
├── MEMORY_PROTOCOL.md
├── _global/
│   ├── index.md
│   └── cases/
└── <project-slug>/
    ├── index.md
    └── cases/
```

`_global/` is for fixes that apply across projects, such as operating system, shell, and CLI issues. `<project-slug>/` holds cases for one repository or project. The CLI initializes the global structure; the installed protocol describes how agents create and maintain project-specific indexes and cases as needed.

## Repository

See the [Agent Memory Kit GitHub repository](https://github.com/okhan02/agent-memory-kit) for the main project documentation, source, and other installation options.
