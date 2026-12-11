#!/usr/bin/env bash
set -euo pipefail

CMD="${1:-sync}"
PURGE=0
CREATE_DIRS=0
EXTRA_PATHS=()

shift || true
while [[ $# -gt 0 ]]; do
  case "$1" in
    --purge) PURGE=1; shift ;;
    --create-dirs) CREATE_DIRS=1; shift ;;
    --path) EXTRA_PATHS+=("${2:-}"); shift 2 ;;
    *) shift ;;
  esac
done

REPO_SLUG="${AGENT_MEMORY_REPO:-okhan02/agent-memory-kit}"
REF="${AGENT_MEMORY_REF:-main}"
RAW_BASE="https://raw.githubusercontent.com/${REPO_SLUG}/${REF}"
MEM_ROOT="${HOME}/.agent-memory"
START_MARKER="<!-- AGENT-MEMORY:START -->"
END_MARKER="<!-- AGENT-MEMORY:END -->"

TARGETS=(
  "${HOME}/.config/opencode/AGENTS.md"
  "${HOME}/.gemini/GEMINI.md"
  "${HOME}/.gemini/AGENTS.md"
  "${HOME}/.gemini/config/AGENTS.md"
  "${HOME}/.codex/AGENTS.md"
  "${HOME}/.claude/CLAUDE.md"
  "${HOME}/.pi/agent/AGENTS.md"
  "${HOME}/.codeium/windsurf/memories/global_rules.md"
)
for p in "${EXTRA_PATHS[@]+"${EXTRA_PATHS[@]}"}"; do
  [[ -n "$p" ]] && TARGETS+=("${p/#\~/$HOME}")
done

fetch_tmp="$(mktemp -d)"
trap 'rm -rf "$fetch_tmp"' EXIT

fetch_template() {
  local name="$1"
  local dest="$2"
  [[ -f "$dest" ]] && return 0
  curl -fsSL "${RAW_BASE}/templates/${name}" -o "$dest"
}

init_store() {
  mkdir -p "${MEM_ROOT}/_global/cases"
  fetch_template "README.md" "${MEM_ROOT}/README.md"
  fetch_template "MEMORY_PROTOCOL.md" "${MEM_ROOT}/MEMORY_PROTOCOL.md"
  if [[ ! -f "${MEM_ROOT}/_global/index.md" ]]; then
    printf '# Global Error Index\n# Format: ID | Tool/Code | Keywords | Short Symptom\n' > "${MEM_ROOT}/_global/index.md"
  fi
}

strip_hook_file() {
  local file="$1"
  [[ -f "$file" ]] || return 0
  # Keep original line endings when Git Bash uses Windows awk.
  awk -v BINMODE=3 -v s="$START_MARKER" -v e="$END_MARKER" '
    function flush_pending(    i) {
      for (i = 1; i <= count; i++) print pending[i]
    }
    {
      marker = $0
      sub(/\r$/, "", marker)
      if (marker == s) {
        flush_pending()
        pending[1] = $0
        count = 1
      } else if (marker == e && count) {
        count = 0
      } else if (count) {
        pending[++count] = $0
      } else {
        print
      }
    }
    END { flush_pending() }
  ' "$file"
}

sync_all() {
  init_store
  curl -fsSL "${RAW_BASE}/templates/README.md" -o "${MEM_ROOT}/README.md"
  curl -fsSL "${RAW_BASE}/templates/MEMORY_PROTOCOL.md" -o "${MEM_ROOT}/MEMORY_PROTOCOL.md"
  local hook_file="${fetch_tmp}/hook-block.md"
  curl -fsSL "${RAW_BASE}/templates/hook-block.md" -o "$hook_file"
  for target in "${TARGETS[@]}"; do
    local dir
    dir="$(dirname "$target")"
    if [[ ! -d "$dir" ]]; then
      if [[ "$CREATE_DIRS" -eq 1 ]]; then mkdir -p "$dir"; else continue; fi
    fi
    local cleaned
    cleaned="$(strip_hook_file "$target")"
    {
      cat "$hook_file"
      if [[ -n "$cleaned" ]]; then printf '\n\n%s\n' "$cleaned"; else printf '\n'; fi
    } > "$target"
    echo "Synced hook: $target"
  done
}

uninstall_all() {
  for target in "${TARGETS[@]}"; do
    [[ -f "$target" ]] || continue
    local cleaned
    cleaned="$(strip_hook_file "$target")"
    if [[ -n "$cleaned" ]]; then printf '%s\n' "$cleaned" > "$target"; else : > "$target"; fi
    echo "Checked/cleaned: $target"
  done
  if [[ "$PURGE" -eq 1 && -d "$MEM_ROOT" ]]; then
    rm -rf "$MEM_ROOT"
    echo "Deleted memory store: $MEM_ROOT"
  fi
}

status_all() {
  echo "Memory store exists: $([[ -d "$MEM_ROOT" ]] && echo true || echo false) (${MEM_ROOT})"
  for target in "${TARGETS[@]}"; do
    [[ -f "$target" ]] || continue
    if grep -qF "$START_MARKER" "$target" && grep -qF "$END_MARKER" "$target"; then
      echo "[HOOKED] $target"
    else
      echo "[PLAIN ] $target"
    fi
  done
}

case "$CMD" in
  init) init_store ;;
  sync) sync_all ;;
  uninstall) uninstall_all ;;
  status) status_all ;;
  *) echo "Usage: install.sh [init|sync|status|uninstall] [--purge] [--create-dirs] [--path <file>]" ;;
esac
