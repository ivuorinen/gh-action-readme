---
name: security-scan
description: Run all project security scans (mise run --continue-on-error security) and summarize findings by tool and severity
---

Run `mise run --continue-on-error security` from the project root. Without the flag, the first scan to fail stops the
others, so a trivy finding could hide what gitleaks would report; with it, every scan runs to the end and the command
still exits non-zero. This executes the tasks in `.mise/tasks/`:

- `osv-scanner scan source -r .` — dependency vulnerability check (OSV, including the Go vulnerability database)
- `gosec ./...` — Go static security analysis
- `trivy fs . --severity HIGH,CRITICAL --exit-code 1` — filesystem vulnerability scan; fails on a finding
- `gitleaks git --verbose --redact` — secrets detection across the git history; found secrets print as REDACTED

For each tool, summarize:

- Count of findings by severity (CRITICAL, HIGH, MEDIUM, LOW)
- Full details for any CRITICAL or HIGH findings: file:line, rule ID, description, remediation

Final verdict:

- **CLEAN**: no HIGH or CRITICAL findings across all tools
- **NEEDS ATTENTION**: list specific items requiring action, ordered by severity
