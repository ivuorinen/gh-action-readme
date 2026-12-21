#!/usr/bin/env bash
# PreToolUse(Bash): block prohibited / destructive shell commands.
# Enforces:
#   - git-conduct.md        — no --no-verify/-n, no force-push (incl. +refspec),
#                             no core.hooksPath override.
#   - no-commit-bylines.md  — no Co-Authored-By/Signed-off-by attribution trailers.
#   - readme-protection.md  — no Bash write to the repo-root README.md.
#   - pre-sensitive-file-guard.sh — no Bash write to credential files.
#   - filesystem destruction — no rm -rf / find -delete on root/home/cwd.
# git options and README.md writes are checked by bash_command_scan.py, which
# parses the command so each option is judged by the command it belongs to.
# The checks below it match the command text.
# Exit 2 blocks the tool call and shows stderr to Claude. Any other non-zero
# exit is a hook failure, which settings.json's "onFailure": "block" also
# turns into a block.
set -uo pipefail

hook_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

# shellcheck source=/dev/null # lib.sh is linted on its own; see its header
. "${hook_dir}/lib.sh"

input=$(cat)
cmd=$(tool_input_field command <<<"$input") || exit 2

[[ -z "$cmd" ]] && exit 0

# --- git-conduct.md, no-commit-bylines.md (-s), readme-protection.md ------------

# Exit 3 means blocked, with the reason on stdout. Any other non-zero status is
# the scanner, mise or python3 failing; fail closed rather than let it through.
scan=$(hook_python "${hook_dir}/bash_command_scan.py" <<<"$input" 2>&1)
case $? in
0) ;;
3)
  echo "$scan" >&2
  exit 2
  ;;
*)
  {
    echo "BLOCKED: command scan failed:"
    echo "$scan"
    echo "If mise or python3 failed, run 'mise install' and 'mise trust' in ${HOOK_REPO_ROOT}."
  } >&2
  exit 2
  ;;
esac

# Normalize newlines so multiline commands match.
cmd_flat=$(echo "$cmd" | tr '\n' ' ')
# Lowercased copy for case-insensitive filename/trailer matching (macOS APFS).
cmd_lower=$(printf '%s' "$cmd_flat" | tr '[:upper:]' '[:lower:]')

# Reports the block reason on stderr, which Claude sees when the hook exits 2.
# It only REPORTS: every call site must be followed immediately by `exit 2`,
# or the prohibited command falls open.
block() {
  local reason="$1"
  echo "BLOCKED: $reason" >&2

  return 0
}

# --- git-conduct.md ------------------------------------------------------------

# core.hooksPath override points git at an alternate/empty hooks dir, either via
# the `git -c` token or the equivalent GIT_CONFIG_* / GIT_CONFIG_GLOBAL|SYSTEM
# environment injection (no `git -c` present).
if echo "$cmd_lower" | grep -qE "git[[:space:]]+-c[[:space:]]+core\.hookspath" 2>/dev/null ||
  echo "$cmd_lower" | grep -qE "(git_config_key_[0-9]+=core\.hookspath|git_config_(global|system)=)" 2>/dev/null; then
  block "overriding core.hooksPath (via git -c or GIT_CONFIG_* env) bypasses required git hooks (git-conduct.md)."
  exit 2
fi

# --- no-commit-bylines.md ------------------------------------------------------

# Matched in the whole text, a here-document message included.
if echo "$cmd_flat" | grep -qE "git[[:space:]]+commit([[:space:]]|$)" 2>/dev/null &&
  echo "$cmd_lower" | grep -qE "(co-authored-by|signed-off-by|co-committed-by)[[:space:]]*:" 2>/dev/null; then
  block "commit attribution trailers are prohibited (no-commit-bylines.md). Remove Co-Authored-By/Signed-off-by lines."
  exit 2
fi

# --- sensitive-file write guard (Bash counterpart) -----------------------------

sens='(\.env(\.[a-z0-9]+)?|\.envrc|\.netrc|\.pgpass|id_rsa|id_dsa|id_ecdsa|id_ed25519'
sens+='|[^[:space:]<>|&;]*\.(pem|key|p12|pfx|p8|der)'
sens+='|[^[:space:]<>|&;]*(secret|credential|password)[^[:space:]<>|&;]*)'
if echo "$cmd_lower" | grep -qE \
  "(>>?[[:space:]]*[^|&;]*${sens}([[:space:]\"']|$)|(cp|mv|tee|install)[[:space:]][^|&;]*${sens}([[:space:]\"']|$))" \
  2>/dev/null; then
  block "writing a credential/secret file from Bash is blocked (pre-sensitive-file-guard.sh). Edit manually."
  exit 2
fi

# --- filesystem destruction ----------------------------------------------------

# rm with a recursive/force flag targeting root, home, cwd, or a system dir.
rm_prefix='(^|[[:space:]|;&(])rm[[:space:]]+(-[a-z]*[rf][a-z]*[[:space:]]+)+'
rm_target='('
rm_target+='/([[:space:]"*]|$)'                 # / or /*
rm_target+='|~([[:space:]/"]|$)'                # ~
rm_target+='|"?\$\{?home\}?"?([[:space:]/"]|$)' # $HOME / ${HOME} / "$HOME"
rm_target+='|\.\.?([[:space:]"]|$)'             # . or ..
rm_target+='|/(etc|usr|bin|sbin|var|lib|system|library|opt|boot|dev|root)([[:space:]/"]|$)'
rm_target+='|/users/[a-z0-9._-]+([[:space:]"]|$)' # home root, not a subpath
rm_target+=')'
if echo "$cmd_lower" | grep -qE "${rm_prefix}${rm_target}" 2>/dev/null; then
  block "destructive rm on a root/home/cwd/system path is not allowed."
  exit 2
fi

# find rooted at /, ~, $HOME, or . combined with -delete / -exec rm.
if echo "$cmd_lower" | grep -qE \
  "find[[:space:]]+(\"?/\"?|~|\"?\$\{?home\}?\"?|\.)[[:space:]].*(-delete|-exec[[:space:]]+rm)" \
  2>/dev/null; then
  block "find ... -delete/-exec rm on a root/home path is not allowed."
  exit 2
fi

exit 0
