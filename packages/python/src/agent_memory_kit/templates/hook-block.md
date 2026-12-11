<!-- AGENT-MEMORY:START -->
## MANDATORY: Autonomous Error Memory (`~/.agent-memory/`)
1. **Before retrying a failed command or web searching an error:** Search `~/.agent-memory/<project-slug>/index.md` and `~/.agent-memory/_global/index.md` (by error code, tool, or keywords) using your available file/search tools or a shell command suited to the active environment. If an ID matches, read ONLY its `cases/<ID>-*.md` file and apply that fix.
2. **Mandatory post-fix log:** After verifying a fix that required >= 2 failed attempts, a config/env/flag change, a docs/web lookup, or a user correction, read `~/.agent-memory/MEMORY_PROTOCOL.md` and write the redacted case file + `index.md` entry under `~/.agent-memory/_global/` (for OS/CLI/tool issues) or `~/.agent-memory/<project-slug>/` (for repo-specific issues) BEFORE replying to the user.
3. **Never skip** qualifying fixes unless the filesystem itself returns a write error. Skip expected no-match exits (e.g., `rg`/`grep` exit 1) and one-off typos.
<!-- AGENT-MEMORY:END -->
