# Autonomous Error-Memory Protocol

Maintain a compact, local error-and-fix memory at `~/.agent-memory/` (resolve `~` to the user home directory on the current OS) to avoid repeating solved debugging, tooling, shell, or formatting mistakes.

## 1. Directory Layout (Auto-Create on First Write)
- Project scope: `~/.agent-memory/<project-slug>/` where `<project-slug>` is the lowercase, hyphenated basename of the Git repo root (or current working directory if not a Git repo).
- Global scope: `~/.agent-memory/_global/` for cross-project issues (OS/shell commands, CLI/package errors, runtime/environment quirks, recurring formatting rules).
- Inside each scope:
  - `index.md` — one-line registry: `ID | keywords | short symptom`
  - `cases/<ID>-<short-slug>.md` — combined error + verified fix (max 15 lines).

## 2. Recall Rule (Lazy — Zero Idle Overhead)
- Do NOT read memory files at the start of a task.
- Trigger lookup ONLY when a command fails, code/build breaks, a tool errors, or a recurring mistake appears.
- Before web searching or retrying blindly:
  1. Check `~/.agent-memory/<project-slug>/index.md` and `~/.agent-memory/_global/index.md` using built-in file/grep tools first, or a shell command matching your active shell (`cat`/`grep` in Bash/MINGW64, `Get-Content`/`Select-String` in PowerShell, `type`/`findstr` in `cmd.exe`).
  2. If an ID matches, read ONLY that specific `cases/<ID>-*.md` file and apply the fix.
## 3. Recording Rule (Mandatory After Verified Fix)
Whenever a command exits non-zero or a build/test/tool error occurs and you subsequently fix and verify it, you MUST log it (in `_global/` for OS/shell/CLI/tooling issues, or `<project-slug>/` for project-specific issues).
Skip ONLY transient network drops, API rate limits, or unverified guesses.

## 4. Deduplication & Overwrite Rule
Before writing, check `index.md` in the target scope:
- **Same error + same fix:** Skip (do not duplicate).
- **Same error + better/faster/cleaner fix:** Overwrite the existing `cases/<ID>-*.md` file and update `Updated:` and `index.md` if keywords changed.
- **New error:** Pick the next sequential ID (`E001`, `E002`, ...) based on existing files in `cases/`, write `cases/<ID>-<short-slug>.md`, and append one line to `index.md`.

## 5. Case File Format (Keep Under 15 Lines)
# <ID>: <short title>
- Scope: <project-slug | _global>
- Tags: <3-5 searchable keywords>
- Updated: <YYYY-MM-DD>

## Symptom
<Exact error string, failing command, or mistake trigger>

## Cause
<1-2 lines on root cause>

## Fix
<Exact command, code pattern, or rule that solves it>