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

# The scanner prints its BLOCKED message on stdout; send it to stderr, which is
# what Claude sees when the hook exits 2.
hook_python "${hook_dir}/inline_yaml_scan.py" --stdin-content >&2
rc=$?

# Only exit 1 means "violation found". Any other non-zero status is the scanner,
# mise or python3 failing; fail closed rather than let an unchecked edit through.
case $rc in
0) exit 0 ;;
1) exit 2 ;;
*)
  echo "BLOCKED: inline-YAML scan failed (exit ${rc}). If mise or python3 failed, run 'mise install' and 'mise trust' in ${HOOK_REPO_ROOT}." >&2
  exit 2
  ;;
esac
