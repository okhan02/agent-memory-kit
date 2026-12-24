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
staged=""
cleanup() {
  if [[ -n "$staged" ]]; then rm -f -- "$staged"; fi
  rm -rf -- "$fetch_tmp"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

stage_output() {
  local dest="$1"
  shift
  if [[ -L "$dest" || ( -e "$dest" && ! -f "$dest" ) ]]; then
    echo "Refusing to replace a link or non-file: $dest" >&2
    return 1
  fi
  staged="$(mktemp "$(dirname -- "$dest")/.agent-memory.tmp.XXXXXXXX")"
  "$@" > "$staged"
}

publish_output() {
  local dest="$1"
  local mode
  if [[ -f "$dest" ]]; then
    mode="$(stat -c '%a' "$dest" 2>/dev/null || stat -f '%Lp' "$dest")"
    chmod "$mode" "$staged"
  fi
  mv -f -- "$staged" "$dest"
  staged=""
}

fetch_template() {
  local name="$1"
  local dest="$2"
  if [[ -f "$dest" && "${3:-}" != refresh ]]; then return 0; fi
  stage_output "$dest" curl -fsSL "${RAW_BASE}/templates/${name}"
  publish_output "$dest"
}

init_store() {
  mkdir -p "${MEM_ROOT}/_global/cases"
  fetch_template "README.md" "${MEM_ROOT}/README.md"
  fetch_template "MEMORY_PROTOCOL.md" "${MEM_ROOT}/MEMORY_PROTOCOL.md"
  if [[ ! -f "${MEM_ROOT}/_global/index.md" ]]; then
    stage_output "${MEM_ROOT}/_global/index.md" printf '# Global Error Index\n# Format: ID | Tool/Code | Keywords | Short Symptom\n'
    publish_output "${MEM_ROOT}/_global/index.md"
  fi
}

render_hook_file() {
  local file="$1"
  local hook_file="$2"
  local final_eol=""
  if [[ -f "$file" ]]; then
    if IFS= read -r _ < <(tail -c 1 "$file"); then final_eol=$'\n'; fi
  else
    file=/dev/null
  fi

  # Delay each record so the final record can retain an absent newline.
  LC_ALL=C AGENT_MEMORY_HOOK_FILE="$hook_file" awk -v BINMODE=3 \
    -v s="$START_MARKER" -v e="$END_MARKER" -v final_eol="$final_eol" '
    function capture(line, eol) {
      raw[++count] = line eol
      if (eol == "\n") sub(/\r$/, "", line)
      if (line == s) {
        if (start && !first_unmatched) first_unmatched = start
        start = count
      } else if (line == e) {
        if (start) {
          paired_end[start] = count
          start = 0
        } else {
          last_stray = count
        }
      }
    }
    NR == 1 {
      bom = sprintf("%c%c%c", 239, 187, 191)
      if (substr($0, 1, 3) == bom) {
        printf "%s", bom
        $0 = substr($0, 4)
      }
    }
    NR > 1 { capture(previous, "\n") }
    { previous = $0 }
    END {
      if (NR) capture(previous, final_eol)
      hook = ENVIRON["AGENT_MEMORY_HOOK_FILE"]
      if (hook != "") {
        while ((result = (getline line < hook)) > 0) {
          sub(/\r$/, "", line)
          # Keep interior blank lines, leaving the managed separator to rendering.
          if (line ~ /^[ \t]*$/) {
            if (hook_started) blanks = blanks line "\n"
          } else {
            printf "%s%s\n", blanks, line
            blanks = ""
            hook_started = 1
          }
        }
        if (result < 0) exit 1
        close(hook)
        separator = hook_started
      }
      for (i = 1; i <= count; i++) {
        # Keep pairs that shield an unmatched start from a later unmatched end.
        if ((i in paired_end) && !(first_unmatched && first_unmatched < i && i < last_stray)) {
          block_start = i
          i = paired_end[i]
          if (block_start == 1 && raw[i + 1] ~ /^\r?\n$/) i++
        } else if (raw[i] != "") {
          if (separator) print ""
          separator = 0
          printf "%s", raw[i]
        }
      }
    }
  ' < "$file"
}

sync_all() {
  init_store
  fetch_template "README.md" "${MEM_ROOT}/README.md" refresh
  fetch_template "MEMORY_PROTOCOL.md" "${MEM_ROOT}/MEMORY_PROTOCOL.md" refresh
  local hook_file="${fetch_tmp}/hook-block.md"
  curl -fsSL "${RAW_BASE}/templates/hook-block.md" -o "$hook_file"
  for target in "${TARGETS[@]}"; do
    local dir
    dir="$(dirname "$target")"
    if [[ ! -d "$dir" ]]; then
      if [[ "$CREATE_DIRS" -eq 1 ]]; then mkdir -p "$dir"; else continue; fi
    fi
    stage_output "$target" render_hook_file "$target" "$hook_file"
    publish_output "$target"
    echo "Synced hook: $target"
  done
}

uninstall_all() {
  local comparison
  for target in "${TARGETS[@]}"; do
    [[ -f "$target" ]] || continue
    stage_output "$target" render_hook_file "$target" ""
    comparison=0
    cmp -s "$staged" "$target" || comparison=$?
    if [[ $comparison -eq 0 ]]; then
      rm -f -- "$staged"
      staged=""
    elif [[ $comparison -eq 1 ]]; then
      publish_output "$target"
      echo "Removed hook from: $target"
    else
      echo "Could not compare hook file: $target" >&2
      return 1
    fi
  done
  if [[ "$PURGE" -eq 1 && -d "$MEM_ROOT" ]]; then
    rm -rf "$MEM_ROOT"
    echo "Deleted memory store: $MEM_ROOT"
  fi
}

status_all() {
  echo "Memory store exists: $([[ -d "$MEM_ROOT" ]] && echo true || echo false) (${MEM_ROOT})"
  local rendered="${fetch_tmp}/rendered.md"
  for target in "${TARGETS[@]}"; do
    [[ -f "$target" ]] || continue
    render_hook_file "$target" "" > "$rendered"
    if ! cmp -s "$rendered" "$target"; then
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
