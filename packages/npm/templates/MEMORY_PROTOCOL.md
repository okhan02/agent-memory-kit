# Autonomous Error-Memory Protocol

Maintain a compact, local error-and-fix memory at `~/.agent-memory/` (resolve `~` to the user home directory on the current OS) to avoid repeating solved debugging, tooling, shell, or formatting mistakes.

## 1. Directory Layout & Scope Routing (Auto-Create on First Write)
- **Global scope (`~/.agent-memory/_global/`):** Use for cross-project issues: OS/shell commands, CLI/package tools (`git`, `gh`, `rg`, `npm`, `node`, `python`, `pwsh`), runtime/environment quirks, sandbox permissions, and tasks run in scratch/home folders (`tmp`, `temp`, `scratch`, `Desktop`, `Downloads`, `$HOME`).
- **Project scope (`~/.agent-memory/<project-slug>/`):** Use ONLY for codebase- or repo-specific issues. `<project-slug>` is the lowercase, hyphenated basename of the Git repo root (or current directory if not a Git repo). If the basename is generic (`app`, `web`, `api`, `src`, `client`, `server`, `frontend`, `backend`), use `<parent>-<basename>`.
- Inside each scope:
  - `index.md` — one-line registry: `ID | Tool/Code | Keywords | Short Symptom`
  - `cases/<ID>-<short-slug>.md` — combined error + verified fix (max 18 lines).

## 2. Recall Rule (Lazy — Zero Idle Overhead)
- Do NOT read memory files at the start of a task.
- Trigger lookup ONLY when a command fails, code/build breaks, a tool errors, or a recurring mistake appears.
- Before web searching or retrying blindly:
  1. Search `~/.agent-memory/<project-slug>/index.md` and `~/.agent-memory/_global/index.md` by error code, tool name, or keywords using built-in file/grep tools first, or a shell command matching your active shell (`cat`/`grep` in Bash/MINGW64, `Get-Content`/`Select-String` in PowerShell, `type`/`findstr` in `cmd.exe`). Match both `E-<4hex>` and legacy `E001` IDs.
  2. If an ID matches, read ONLY that specific `cases/<ID>-*.md` file and apply the fix.
  3. **Self-healing:** If a recalled fix fails its `Verify:` check in the current environment, do NOT blindly retry it—solve fresh and overwrite the case file with the updated fix and `Env:`.

## 3. Recording Rule (Objective Threshold — Mandatory After Verified Fix)
After verifying a fix, you MUST log it if AT LEAST ONE of these occurred:
- Required **>= 2 failed attempts** to resolve.
- Required a **config, dependency, flag, or environment change**.
- Required a **web search or docs lookup**.
- Required a **user correction**.

Skip ONLY: expected non-zero exits (e.g., `rg`/`grep` exit `1` for no matches), one-off typos fixed immediately, transient network drops, API rate limits, or unverified guesses.

## 4. Deduplication, IDs & Overwrite Rule
Before writing, check `index.md` in the target scope:
- **Same error + same fix:** Skip (do not duplicate).
- **Same error + better/faster/cleaner fix:** Overwrite the existing `cases/<ID>-*.md` file and update `Updated:`, `Env:`, and `index.md` if needed.
- **New error:** Generate a 4-character lowercase hex ID (`E-<4hex>`, e.g., `E-7f3a`), write `cases/<ID>-<short-slug>.md`, and append one line to `index.md`.

## 5. Case File Format (Max 18 Lines) & Redaction
Before writing, redact ALL secrets, API keys, tokens, passwords, and absolute local/home paths (replace with `<SECRET>`, `<TOKEN>`, `~`, or `<REPO>`).

# <ID>: <short title>
- Scope: <project-slug | _global>
- Env: <OS / shell / runtime version, or "any">
- Tags: <3-5 searchable keywords>
- Updated: <YYYY-MM-DD>

## Symptom
<Exact error string, error code, failing command, or trigger>

## Cause
<1-2 lines on root cause>

## Fix
<Exact command, code pattern, or rule that solves it>

## Verify
<1-line command or check proving the fix works>

## Avoid (optional)
<1-line dead-end fix that fails or causes side effects>
