# shellcheck shell=bash
# Shared helpers for the Claude Code hooks in this directory. Sourced, not run:
#   . "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
# Callers mark the line `# shellcheck source=/dev/null`: shellcheck checks this
# file as a .sh file in its own right, and following it from a caller would
# fail whenever a run (a commit's changed files, say) does not include it,
# because .shellcheckrc does not set external-sources.
#
# The hooks run python3 through mise, from the Python pinned in mise.toml, so
# they behave the same on every machine. Hooks fail closed: when mise or the
# payload is broken, a guard blocks the tool call (exit 2) instead of letting
# it through unchecked.

# Absolute repository root, from this file's own location (.claude/hooks/), so
# it does not depend on the directory Claude Code runs the hook from.
HOOK_REPO_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)

# Runs the python3 pinned in mise.toml with the given arguments. -C makes mise
# read this repository's mise.toml whatever the current directory is. -B writes
# no __pycache__ into the checkout when a scanner imports a module beside it.
hook_python() {
  mise -C "$HOOK_REPO_ROOT" exec -- python3 -B "$@"
}

# Reads a Claude Code hook payload (JSON) on stdin and prints
# tool_input[FIELD], or nothing when the field is absent. Returns 0 on success.
# On a mise or JSON failure it prints "BLOCKED: <cause>" to stderr and returns
# 2; callers exit 2 so the tool call is blocked. Python's stderr never reaches
# the printed value.
tool_input_field() {
  local field="$1" value err_file err rc

  err_file=$(mktemp) || {
    echo "BLOCKED: hook could not create a temporary file to read tool_input.${field}" >&2
    return 2
  }
  value=$(hook_python -c \
    'import json, sys; print(json.load(sys.stdin).get("tool_input", {}).get(sys.argv[1], ""))' \
    "$field" 2>"$err_file")
  rc=$?
  err=$(<"$err_file")
  rm -f "$err_file"

  if [[ $rc -ne 0 ]]; then
    {
      echo "BLOCKED: hook could not read tool_input.${field} (exit ${rc}):"
      echo "$err"
      echo "If mise or python3 failed, run 'mise install' and 'mise trust' in ${HOOK_REPO_ROOT}."
    } >&2
    return 2
  fi

  printf '%s\n' "$value"
}
