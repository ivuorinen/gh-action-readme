#!/usr/bin/env bash
# PreToolUse: enforce readme-protection.md — block any write to /README.md.
# Exit 2 blocks the tool call and shows stderr to Claude. Any other non-zero
# exit is a hook failure, which settings.json's "onFailure": "block" also
# turns into a block.
set -uo pipefail

# shellcheck source=/dev/null # lib.sh is linted on its own; see its header
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

input=$(cat)
file_path=$(tool_input_field file_path <<<"$input") || exit 2

[[ -z "$file_path" ]] && exit 0

REPO_ROOT=$(git -C "$(dirname "$file_path")" rev-parse --show-toplevel 2>/dev/null) || exit 0

# Normalize to an absolute physical path so relative inputs like "./README.md"
# are caught, and so a checkout reached through a symlinked directory compares
# equal to the physical root git reports above.
abs_file_path=$(cd "$(dirname "$file_path")" 2>/dev/null && echo "$(pwd -P)/$(basename "$file_path")") || abs_file_path="$file_path"

# Case-insensitive compare: on macOS APFS, README.md/readme.md/ReadMe.md are the
# same file, so lowercase both sides before matching.
abs_lower=$(printf '%s' "$abs_file_path" | tr '[:upper:]' '[:lower:]')
target_lower=$(printf '%s' "${REPO_ROOT}/README.md" | tr '[:upper:]' '[:lower:]')

if [[ "$abs_lower" == "$target_lower" ]]; then
  echo "BLOCKED: /README.md is protected (readme-protection.md). Use /tmp/ or testdata/ for test output." >&2
  exit 2
fi

exit 0
