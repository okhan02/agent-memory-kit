<!-- AGENT-MEMORY:START -->
## MANDATORY: Autonomous Error Memory (`~/.agent-memory/`)
1. **Before retrying a failed command or web searching an error:** Check `~/.agent-memory/<project-slug>/index.md` and `~/.agent-memory/_global/index.md` using your available file/search tools or a shell command suited to the active environment. If an ID matches, read ONLY its `cases/<ID>-*.md` file and apply that fix.
2. **Mandatory post-fix log:** Whenever ANY command exits non-zero, or a build/test/runtime error occurs and you subsequently fix and verify it, read `~/.agent-memory/MEMORY_PROTOCOL.md` and write the case file + `index.md` entry under `~/.agent-memory/<project-slug>/` (or `_global/` for environment/CLI/tool issues) BEFORE replying to the user. Use your available file tools or a shell command suited to the active environment if writes outside the workspace require shell execution.
3. **Never skip** unless the filesystem itself returns a write error.
<!-- AGENT-MEMORY:END -->
