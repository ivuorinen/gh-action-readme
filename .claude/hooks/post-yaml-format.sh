#!/usr/bin/env bash
# PostToolUse: run yamlfmt on edited YAML files.
# Uses the yamlfmt pinned in mise.toml, the same binary the git hook runs.
# Only files in this repository are formatted; testdata/ is excluded to match
# the git hook's yamlfmt exclusion pattern.
set -uo pipefail

# shellcheck source=/dev/null # lib.sh is linted on its own; see its header
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

input=$(cat)
file_path=$(tool_input_field file_path <<<"$input") || exit 2

[[ "$file_path" == *.yml || "$file_path" == *.yaml ]] || exit 0
[[ "$file_path" == */testdata/* ]] && exit 0

REPO_ROOT=$(git -C "$(dirname "$file_path")" rev-parse --show-toplevel 2>/dev/null) || exit 0
[[ "$REPO_ROOT" == "$HOOK_REPO_ROOT" ]] || exit 0
cd "$REPO_ROOT" || {
  echo "Error: cannot cd to repo root: $REPO_ROOT" >&2
  exit 1
}

echo "→ yamlfmt $(basename "$file_path")"
mise -C "$HOOK_REPO_ROOT" exec -- yamlfmt "$file_path" 2>&1
exit 0
