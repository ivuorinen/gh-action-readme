#!/usr/bin/env bash
# PostToolUse: run golangci-lint --fix on the package containing the edited Go file.
# Uses the golangci-lint pinned in mise.toml, the same binary the git hook and CI run.
# Only files in this repository are linted.
set -uo pipefail

# shellcheck source=/dev/null # lib.sh is linted on its own; see its header
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

input=$(cat)
file_path=$(tool_input_field file_path <<<"$input") || exit 2

[[ "$file_path" == *.go ]] || exit 0

REPO_ROOT=$(git -C "$(dirname "$file_path")" rev-parse --show-toplevel 2>/dev/null) || exit 0
[[ "$REPO_ROOT" == "$HOOK_REPO_ROOT" ]] || exit 0
cd "$REPO_ROOT" || {
  echo "Error: cannot cd to repo root: $REPO_ROOT" >&2
  exit 1
}

rel_dir=$(dirname "${file_path#"${REPO_ROOT}"/}")
if [[ "$rel_dir" == "." ]]; then
  pkg="./..."
else
  pkg="./${rel_dir}/..."
fi

echo "→ golangci-lint --fix ${pkg}"

rc=0
output=$(mise -C "$HOOK_REPO_ROOT" exec -- golangci-lint run --fix "$pkg" 2>&1) || rc=$?

if [[ -n "${output:-}" ]]; then
  echo "$output" | head -60
fi

exit $rc
