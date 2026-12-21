#!/usr/bin/env bash
# PreToolUse(Edit|Write): enforce no-inline-yaml-in-tests.md.
# Blocks edits to *_test.go whose pending content embeds a YAML-shaped document in
# a Go string literal (raw backtick, or double-quoted with \n escapes decoded).
#
# The detection lives in inline_yaml_scan.py so the identical logic also runs as a
# pre-commit hook over staged files — a PreToolUse hook is advisory by construction
# and cannot be the only line of defence.
# Exit 2 blocks the tool call and shows stderr to Claude. Any other non-zero
# exit is a hook failure, which settings.json's "onFailure": "block" also
# turns into a block.
set -uo pipefail

hook_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

# shellcheck source=/dev/null # lib.sh is linted on its own; see its header
. "${hook_dir}/lib.sh"

# The scanner reports a violation as exit 1 with a BLOCKED message on stdout.
# mise and python3 also exit 1 when they fail (an untrusted config, a
# traceback), so exit 1 without that message is a failure, like any other
# non-zero status; fail closed rather than let an unchecked edit through.
# Their own stderr passes straight through to Claude.
scan=$(hook_python "${hook_dir}/inline_yaml_scan.py" --stdin-content)
rc=$?

if [[ $rc -eq 0 ]]; then
  exit 0
fi
if [[ $rc -eq 1 && $scan == BLOCKED:* ]]; then
  echo "$scan" >&2
  exit 2
fi
{
  echo "BLOCKED: inline-YAML scan failed (exit ${rc}).${scan:+ $scan}"
  echo "If mise or python3 failed, run 'mise install' and 'mise trust' in ${HOOK_REPO_ROOT}."
} >&2
exit 2
