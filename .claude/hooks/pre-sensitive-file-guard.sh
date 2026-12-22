#!/usr/bin/env bash
# PreToolUse: block writes to files whose names suggest sensitive content.
# Exit 2 blocks the tool call and shows stderr to Claude. Any other non-zero
# exit is a hook failure, which settings.json's "onFailure": "block" also
# turns into a block.
set -uo pipefail

# shellcheck source=/dev/null # lib.sh is linted on its own; see its header
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

input=$(cat)
file_path=$(tool_input_field file_path <<<"$input") || exit 2

[[ -z "$file_path" ]] && exit 0

basename_lower=$(basename "$file_path" | tr '[:upper:]' '[:lower:]')

# Block .env files
if [[ "$basename_lower" == ".env" || "$basename_lower" == .env.* ]]; then
  echo "BLOCKED: .env files may contain secrets. Edit manually outside Claude." >&2
  exit 2
fi

# Block certificate and private key files by extension
if echo "$basename_lower" | grep -qE "\.(pem|key|p12|pfx|p8|der)$" 2>/dev/null; then
  echo "BLOCKED: Filename suggests a private key or certificate: $(basename "$file_path"). Edit manually." >&2
  exit 2
fi

# Block extensionless credential files (SSH keys, direnv, netrc). These have no
# extension, so the code-ext exemption below would otherwise never reach them —
# but check first so an unlucky name can never slip through.
case "$basename_lower" in
id_rsa | id_dsa | id_ecdsa | id_ed25519 | id_rsa.* | .envrc | .netrc | .pgpass | .npmrc)
  echo "BLOCKED: $(basename "$file_path") commonly holds credentials. Edit manually outside Claude." >&2
  exit 2
  ;;
*) ;; # intentional fall-through
esac

# Block secret-store config/data files by name using word-boundary matching.
# Code files are exempt — they handle secrets programmatically, not store them.
case "$basename_lower" in
*.go | *.ts | *.js | *.jsx | *.tsx | *.py | *.rb | *.java | *.rs | *.c | *.cpp | *.h)
  exit 0
  ;;
*) ;; # intentional fall-through: continue to name-based checks below
esac

if echo "$basename_lower" | grep -qE "\b(secret|credential|password)(s)?\b" 2>/dev/null; then
  echo "BLOCKED: Filename suggests a secret store: $(basename "$file_path"). Edit manually." >&2
  exit 2
fi

exit 0
