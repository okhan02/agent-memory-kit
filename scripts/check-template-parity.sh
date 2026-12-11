#!/usr/bin/env bash
set -euo pipefail

for template in MEMORY_PROTOCOL.md hook-block.md README.md; do
  reference="templates/$template"
  expected=$(sha256sum "$reference")
  for directory in packages/npm/templates packages/python/src/agent_memory_kit/templates; do
    candidate="$directory/$template"
    actual=$(sha256sum "$candidate")
    if [[ ${expected%% *} != "${actual%% *}" ]]; then
      printf 'SHA-256 mismatch: %s differs from %s\n' "$candidate" "$reference" >&2
      exit 1
    fi
  done
done

printf 'All package templates match the source templates (SHA-256).\n'
