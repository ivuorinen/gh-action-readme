# Move to mise-managed tooling — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every tool this repo runs is pinned once in `mise.toml`, installed from prebuilt release binaries, and run
identically by mise tasks, git hooks, Claude Code hooks and CI.

**Architecture:**

- `mise.toml` and `mise.lock` pin the tools. Go's version comes from `go.mod`'s `toolchain` line.
- Bash file tasks in `.mise/tasks/` replace the Makefile.
- prek runs `.pre-commit-config.yaml`, using builtin hooks plus `mise exec --` local hooks.
- Workflows install tools with `jdx/mise-action` and call the same tasks.

**Tech Stack:** mise 2026.12.14, prek 0.6.1, aqua/github backends, GitHub Actions, Renovate (mise manager), Claude
Code hooks (`onFailure: "block"`).

**Spec:** `docs/superpowers/specs/2026-12-20-mise-managed-tooling-design.md`. Read it first; this plan argues from it.
The reference implementation is `ivuorinen/a`, cloned at `/tmp/claude-1000/s/509010845689/scratchpad/ref-a/a`.
Re-clone with `gh repo clone ivuorinen/a` if that path is gone.

## Global Constraints

- **Version pins:** a tool version appears only in `mise.toml`. Go is pinned only by `go.mod`'s `toolchain go1.27.5`.
- **No source builds:** no `go:`, `cargo:`, `npm:`, `pipx:` or `pypi:` backends. `python.compile = false`.
- **Pinned action and mise:** `jdx/mise-action@409a78585f16b1cb5a75497118d8054c35839b01 # v5.6.2` with
  `version: 2026.12.14` in every workflow.
- **Task files:**
  - One extension-less bash file per task in `.mise/tasks/`: `#!/usr/bin/env bash`, `#MISE description="…"` on
    line 2, `set -euo pipefail`, mode 0755.
  - Indent with tabs: `.editorconfig`'s `[*]` section applies to extension-less files, and shfmt reads it.
  - Comment anything non-obvious, as `a`'s tasks do.
- **README.md:** the maintainer allowed edits for this work (2026-12-21). Edit it with the Edit tool before Task 7
  makes the README guard block, and never bypass the guard. Never run `mise run readme`.
- **Code and lint rules:** EditorConfig violations, lines over 120 characters, and Go functions over cyclomatic
  complexity 10 are blocking. Never change lint config (`.golangci.yml`, `.markdownlint.json`, `.editorconfig*`,
  `.yamlfmt.yml`, `.shellcheckrc`) to make a check pass.
- **Command routing:** run every build, test, lint and scan command through the context-mode `ctx_execute` tool
  (user rule). Plain Bash is only for git writes, `mkdir`/`rm`/`mv`/`cp` and `chmod`.
- **Git:**
  - Commits only in Task 10, staged by explicit path.
  - No `--no-verify`, no force-push, no attribution trailers.
  - Subjects are conventional and under 100 characters.
  - Push of `feat/move-to-mise-managed-tooling` is approved. A PR needs the maintainer's explicit yes.
- **Shared values:**
  - Coverage threshold: `72.0`.
  - License allowlist: `Apache-2.0,BSD-2-Clause,BSD-3-Clause,ISC,MIT,MPL-2.0,Unlicense,0BSD`.

## Review Focus

1. **Guard run from another cwd:** a guard hook invoked while the session's cwd is a subdirectory or `/tmp` must
   still block a README write. Tested in Task 7, Step 6.
2. **mise unavailable when a guard runs** (no mise on PATH, untrusted config): the guard must block with a message
   naming mise, never allow. Tested in Task 7, Step 6.
3. **Valid payload without the guarded field** (Bash with empty `command`, Write without `file_path`): the guard must
   allow (exit 0). A fail-closed guard must not wedge ordinary calls. Tested in Task 7, Step 6.
4. **A license outside the allowlist:** `licenses` must fail. A gate that cannot fail is worse than none. Tested in
   Task 3, Step 5.
5. **Untracked new files:** `prek run --all-files` sees only tracked files, so the hooks must be shown to actually
   run on the new task scripts and configs ("Passed", not "Skipped"). Tested in Task 5, Step 7.

---

### Task 1: Pin every tool in `mise.toml` and lock it

**Files:**

- Create: `mise.toml`, `mise.lock`

**Interfaces:**

- Produces: these exact tool keys, which later tasks put in `MISE_ENABLE_TOOLS`. Versions as listed.

  ```toml
  [tools]
  "aqua:golangci/golangci-lint" = "2.16.0"
  "aqua:securego/gosec" = "2.30.0"
  "github:go-gremlins/gremlins" = { version = "0.9.2", version_prefix = "v" }
  "aqua:oligot/go-mod-upgrade" = "0.13.0"
  "aqua:google/osv-scanner" = "2.8.0"
  "aqua:editorconfig-checker/editorconfig-checker" = "4.0.2"
  "aqua:google/yamlfmt" = "0.21.0"
  "aqua:rvben/rumdl" = "0.4.2"
  "aqua:mvdan/sh" = "3.12.0"            # shfmt
  "aqua:koalaman/shellcheck" = "0.11.0"
  "aqua:rhysd/actionlint" = "1.7.12"
  "aqua:crate-ci/committed" = "1.1.12"
  python = "3.15.3"
  "aqua:j178/prek" = "0.6.1"
  "aqua:gitleaks/gitleaks" = "8.30.1"
  "aqua:aquasecurity/trivy" = "0.77.0"
  "aqua:goreleaser/goreleaser" = "2.20.6"
  "aqua:sigstore/cosign" = "3.1.6"
  "aqua:anchore/syft" = "1.58.0"

  [settings]
  idiomatic_version_file_enable_tools = ["go"]
  python.compile = false
  ```

- [ ] **Step 1: Write `mise.toml`**

  Use the keys above, grouped with a comment per group in the style of `a`'s `mise.toml`: Go analysis, hooks,
  security, release.

  The header comment must say three things:
  - `mise.toml` is the only version source; Go comes from `go.mod`.
  - Explicit backends are used so Renovate's mise manager can update every entry. Cite the `version_prefix` reason
    for gremlins.
  - After changing a version, run `mise lock` and commit `mise.lock`.

- [ ] **Step 2: Trust and install**

  Run: `mise trust && mise install`
  Expected: exit 0. No line in the output mentions compiling or building.

- [ ] **Step 3: Verify no build-from-source backend and precompiled python**

  - Run: `rg -n '^"?(go|cargo|npm|pipx|pypi):' mise.toml`. Expected: no matches.
  - Run: `mise settings get python.compile`. Expected: `false`.
  - Run: `mise exec -- golangci-lint version`. Expected: contains `2.16.0`.
  - Run: `mise exec -- go version`. Expected: `go1.27.5`.

- [ ] **Step 4: Generate the lockfile**

  Run: `mise lock --platform linux-x64,linux-arm64,linux-x64-musl,linux-arm64-musl,macos-x64,macos-arm64,windows-x64`.
  If a tool publishes no asset for a platform, mise reports it; leave that platform absent for that tool.

  Then run `mise install --locked`. Expected: exit 0.

### Task 2: Build, test, coverage and dependency tasks

**Files:**

- Create in `.mise/tasks/`: `build`, `clean`, `readme`, `test`, `test-race`, `test-property`, `test-mutation`,
  `coverage`, `coverage-check`, `deps-check`, `deps-update`, `deps-update-all`

**Interfaces:**

- Consumes: Task 1 tools.

- Produces: task names used by workflows (`coverage-check`, `test-race`) and docs (all of them). `coverage-check`
  reads env `COVERAGE_THRESHOLD`, default `72.0`.

- [ ] **Step 1: Write the tasks.** Commands are fixed by the spec's task table. Values to copy exactly:
  - `clean`: `rm -rf dist/ gh-action-readme coverage.out coverage.html`.
  - `readme`: `go run . gen --config config.yml --output-format=md`. Never run it.
  - `test-property`:
    - `go test -v ./internal/validation -run ".*Properties" -timeout 30s`
    - `go test -v ./internal -run ".*Properties" -timeout 30s`
  - `test-mutation`:
    - `gremlins unleash --timeout-coefficient 10 --workers 1 ./internal`
    - `gremlins unleash --timeout-coefficient 20 --workers 1 ./internal/validation`
  - `coverage`:
    1. Run `go test ./... -coverprofile=coverage.out -covermode=atomic`.
    2. Print `go tool cover -func=coverage.out`'s total line, then the per-function table sorted by percentage,
       highest first.
    3. Write `coverage.html` with `go tool cover -html=coverage.out -o coverage.html`.
  - `coverage-check`:
    1. Run `go test -cover -coverprofile=coverage.out ./...`.
    2. Read the `total:` percentage and compare it with awk against `${COVERAGE_THRESHOLD:-72.0}`.
    3. Print `✅ Coverage X% meets threshold Y%` and exit 0, or `❌ Coverage X% is below threshold Y%` and exit 1.
    4. If the total can't be read, fail.
  - `deps-check`: `go list -u -m all`.
  - `deps-update`: `go-mod-upgrade`, then `go mod tidy`.
  - `deps-update-all`: `go get -u ./...`, then `go mod tidy`.

- [ ] **Step 2: Make executable and lint the scripts**

  Run: `chmod 0755 .mise/tasks/*`, then `mise exec -- shellcheck .mise/tasks/*` and `mise exec -- shfmt -d .mise/tasks/`.
  Expected: no output from either.

- [ ] **Step 3: Verify the tasks are listed**

  Run: `mise tasks ls`. Expected: all 12 names, each with its description.

- [ ] **Step 4: Run them**

  Run each and check its expected result:
  - `mise run build`: `./gh-action-readme` exists.
  - `mise run test`: passes.
  - `mise run test-race`: passes.
  - `mise run test-property`: passes.
  - `mise run coverage`: `coverage.out` and `coverage.html` exist and the total line prints.
  - `mise run coverage-check`: prints ✅, exit 0.
  - `mise run deps-check`: exit 0.
  - `mise exec -- gremlins unleash --dry-run ./internal/validation`: exit 0 and lists mutants.

- [ ] **Step 5: Prove the coverage gate can fail**

  Run: `COVERAGE_THRESHOLD=101 mise run coverage-check`. Expected: `❌ Coverage …% is below threshold 101%`, exit 1.

### Task 3: License and security tasks

**Files:**

- Create in `.mise/tasks/`: `licenses`, `vuln`, `gosec`, `trivy`, `gitleaks`, `security`
- Modify: `.goreleaser.yaml`, where `before.hooks` item `make licenses` becomes `mise run licenses`
- Modify: `.gitignore`. Remove the `/.licenses-tmp/` entry and its comment; `make licenses` becomes `mise run licenses`
  in the remaining comment.
- Delete: `scripts/gen-third-party-licenses.go`

**Interfaces:**

- Produces:
  - `THIRD_PARTY_LICENSES.md`, still gitignored and packed by GoReleaser.
  - Task names `licenses`, `vuln`, `gosec`, `trivy`, `gitleaks` and `security`.

- [ ] **Step 1: Write `vuln`, `gosec`, `trivy`, `gitleaks`**

  - `vuln`: `osv-scanner scan source -r .`. A comment explains that Go call analysis comes from the embedded
    govulncheck library and needs `go` on PATH.
  - `gosec`: `gosec ./...`
  - `trivy`: `trivy fs . --severity HIGH,CRITICAL`
  - `gitleaks`: `gitleaks git --verbose`

- [ ] **Step 2: Write `security`**

  Header line 3: `#MISE depends=["vuln", "gosec", "trivy", "gitleaks"]`. Body: `echo "All security scans completed"`.

- [ ] **Step 3: Write `licenses`**

  1. Run `osv-scanner scan source --licenses="$allowed" -r .` with the allowlist from Global Constraints.
     - A comment notes that this flag runs the vulnerability scan too. A known vulnerability therefore fails this
       task and, through GoReleaser's before-hook, a release.
     - `osv-scanner.toml` `[[IgnoredVulns]]` is the standard escape hatch.
  2. Regenerate `THIRD_PARTY_LICENSES.md` from
     `go list -deps -f '{{with .Module}}{{.Path}}\t{{.Version}}\t{{.Dir}}{{end}}' .`, piped through `LC_ALL=C sort -u`.
     - Skip the main module.
     - Take `LICENSE LICENSE.txt LICENSE.md COPYING NOTICE` from each module directory.
     - Keep the old generator's output format exactly:
       - a `# Third-Party Licenses` heading;
       - the intro paragraph, ending `Regenerate with \`mise run licenses\`.`;
       - a `Modules: N` line;
       - per file: `\n---\n\n## <path> <version>\n\n_License file: <name>_\n\n` followed by a plain fenced block
         holding the trimmed text.
  3. Print `wrote THIRD_PARTY_LICENSES.md covering N modules`.

- [ ] **Step 4: Run them**

  - Run `mise run licenses`.
    - Expected: exit 0, and the "wrote … covering N modules" line.
    - N must equal the count of non-main modules with a license file:
      `go list -deps -f '{{with .Module}}{{.Path}}{{end}}' . | sort -u`, minus `github.com/ivuorinen/gh-action-readme`.
  - Run `mise run security`. Expected: all four run.
  - If `vuln` or `gosec` report findings, stop and report them to the maintainer. Do not suppress them.
  - Run `mise exec -- goreleaser check`. Expected: exit 0.

- [ ] **Step 5: Prove the license gate can fail**

  Run: `mise exec -- osv-scanner scan source --licenses=MIT -r .`.
  Expected: non-zero exit, with license violations listing the Apache-2.0 / BSD modules.

### Task 4: Release tasks, `scripts/release.sh`, remove the Makefile

**Files:**

- Create: `.mise/tasks/release` (`goreleaser release --clean --snapshot`) and `.mise/tasks/release-publish`
  (`goreleaser release --clean`). Comments as in `a`'s, including the `--skip-publish` history.
- Modify: `scripts/release.sh`
- Delete: `Makefile`

**Interfaces:**

- Produces: task `release-publish`, which `release.yml` calls (Task 8).

- [ ] **Step 1: Edit `scripts/release.sh`**

  - Every `goreleaser`, `golangci-lint` and `go test` call becomes `mise exec -- <cmd>`.
  - The `command -v goreleaser` check becomes a `mise exec -- goreleaser --version` check. On failure, print
    `run 'mise install'` instead of the brew hint.
  - The `npx … @commitlint/cli@19.6.1 --from HEAD~10 --to HEAD` block becomes
    `mise exec -- committed HEAD~10..HEAD`, failing the script on non-zero.

- [ ] **Step 2: Verify the script**

  - Run: `bash -n scripts/release.sh && mise exec -- shellcheck scripts/release.sh`. Expected: no output.
  - Run: `rg -n 'npx|commitlint|brew' scripts/release.sh`. Expected: no matches.

- [ ] **Step 3: Verify the release path without publishing**

  Run: `mise exec -- goreleaser build --snapshot --clean`. Expected: exit 0, binaries for the 6 targets under `dist/`.
  Then run `mise run clean`.

- [ ] **Step 4: Delete the Makefile and check nothing still calls make**

  Run: `rm Makefile`.

  Then run:
  `rg -n '\bmake (test|lint|build|licenses|security|coverage|format|clean|deps|pre-commit|devtools)' -g '!*.md' -g '!docs/**' -g '!.claude/**' .`
  Expected: matches only in `.github/workflows/` (fixed in Task 8).

### Task 5: Git hooks on prek and committed; `lint`, `lint-config`, `format` tasks

**Files:**

- Rewrite: `.pre-commit-config.yaml`
- Create: `committed.toml`; `.mise/tasks/lint` (`prek run --all-files`); `.mise/tasks/lint-config`
  (`golangci-lint config verify --verbose`); `.mise/tasks/format` (`golangci-lint fmt`, then `yamlfmt .`)
- Delete: `.commitlintrc.json`

**Interfaces:**

- Produces: hook ids `golangci-lint` (CI skips it via `SKIP`) and `editorconfig-checker`. Task `lint`.

- [ ] **Step 1: Write `.pre-commit-config.yaml`**

  - The header comment says no versions live here, as in `a`'s.
  - Top-level `default_install_hook_types: [pre-commit, commit-msg]`.
  - `repo: builtin`: the current pre-commit-hooks list, ids, args and excludes unchanged, `pretty-format-json`
    included.
  - `repo: local`: every hook has `language: system`. `golangci-lint` and `go-mod-tidy` have
    `pass_filenames: false` and `require_serial: true`.

  | id | entry | selection |
  | -- | ----- | --------- |
  | go-mod-tidy | `mise exec -- go mod tidy` | `files: (\.go$)\|(\bgo\.mod$)` |
  | golangci-lint | `mise exec -- golangci-lint run` | same files |
  | yamlfmt | `mise exec -- yamlfmt` | `types: [yaml]`, `exclude: ^testdata/` |
  | rumdl | `mise exec -- rumdl check --fix` | `types: [markdown]`, `exclude: ^testdata/` |
  | editorconfig-checker (alias `ec`) | `mise exec -- editorconfig-checker` | `types: [text]` |
  | shfmt | `mise exec -- shfmt --write` | `types: [shell]`, `exclude_types: [csh, tcsh, zsh]` |
  | shellcheck | `mise exec -- shellcheck` | `types: [shell]`, `require_serial: true` |
  | no-inline-yaml-in-tests | `mise exec -- python3 .claude/hooks/inline_yaml_scan.py` | `files: _test\.go$` |
  | actionlint | `mise exec -- actionlint -shellcheck=` | `types: [yaml]`, `files: ^\.github/workflows/` |
  | committed | `mise exec -- committed --fixup --wip --commit-file` | `stages: [commit-msg]` |

  `\|` above is markdown table escaping; the YAML value is `(\.go$)|(\bgo\.mod$)`.

- [ ] **Step 2: Write `committed.toml`**

  ```toml
  style = "conventional"
  allowed_types = ["feat", "fix", "docs", "style", "refactor", "perf", "test", "chore", "ci", "build", "revert"]
  subject_length = 100
  line_length = 100
  subject_capitalized = false
  subject_not_punctuated = true
  imperative_subject = false
  ```

  Then delete `.commitlintrc.json`.

- [ ] **Step 3: Test the commit rules**

  Pipe each message to `mise exec -- committed --commit-file -`.

  Expected exit 0:
  - `feat: add mise tasks`
  - `fix(deps): bump x`, then a blank line and a body
  - a 100-character header

  Expected non-zero:
  - `feature: add x` (type not allowed)
  - `feat: add x.` (punctuated)
  - `feat:` (empty subject)
  - a 101-character header

  If the 101-character header passes, committed counts only the description. Record that in the spec as a deviation
  from commitlint's `header-max-length` and tell the maintainer; do not work around it.

- [ ] **Step 4: Install the git hooks and check survival across upgrades**

  Run: `mise exec -- prek install` (add prek's overwrite flag if it refuses the existing pre-commit hook).

  Then inspect `.git/hooks/pre-commit` and `.git/hooks/commit-msg`.
  - If they embed a versioned path (`…/installs/…prek/0.6.1/…`), reinstall through the mise shim:
    `mise reshim && ~/.local/share/mise/shims/prek install` (the shim dir is `$MISE_DATA_DIR/shims`).
  - The hook must resolve prek without a version in its path.
  - Record the install command for Task 9's docs.

- [ ] **Step 5: README.md check-only pass (spec: "README.md during lint runs")**

  Run each check, expecting it clean:
  - `mise exec -- rumdl check README.md` (no `--fix`)
  - `mise exec -- editorconfig-checker README.md`
  - `rg -n '[ \t]$' README.md | rg -v '[^ \t]  $'`: no lines (trailing whitespace other than a markdown hard break)
  - `rg -c $'\r' README.md`: no matches
  - `README.md` ends in exactly one `\n`

  If any check flags README.md, stop and hand the findings to the maintainer. Run no fixer.

- [ ] **Step 6: Run the hooks over tracked files**

  Run: `SKIP=golangci-lint mise run lint`.
  - Fix every finding in the offending file, never in config.
  - Re-run until every hook reports Passed or Skipped.
  - golangci-lint findings belong to Task 6.

- [ ] **Step 7: Run the hooks over the new untracked files (Review Focus 5)**

  Run: `mise exec -- prek run --files mise.toml committed.toml .pre-commit-config.yaml .mise/tasks/*`.
  Expected: shellcheck, shfmt, editorconfig-checker and check-toml report **Passed**, not "(no files to check)". If
  prek skips untracked paths, run each tool on those files directly instead, and note it.

### Task 6: Fix golangci-lint 2.16.0 findings

**Files:**

- Modify: whichever Go files golangci-lint 2.16.0 reports.

- [ ] **Step 1: List the findings**

  Run: `mise exec -- golangci-lint run --fix=false`. Record the count per linter.

- [ ] **Step 2: Fix every finding in source**

  - Keep each function's cyclomatic complexity at 10 or below; extract helpers where needed.
  - Lines stay at 120 characters or fewer.
  - Add no `//nolint` unless the finding is a demonstrable false positive. Justify it inline and tell the
    maintainer.
  - Never edit `.golangci.yml`.

- [ ] **Step 3: Verify**

  - Run: `mise exec -- golangci-lint run --fix=false`. Expected: `0 issues.`
  - Run `mise run test`, `mise run test-race` and `mise run coverage-check`. Expected: pass, coverage ✅ at 72.0 or
    above.

### Task 7: Claude Code guards: mise, real blocking, fail closed

**Files:**

- Create: `.claude/hooks/lib.sh`
- Modify:
  - `.claude/hooks/pre-readme-guard.sh`
  - `.claude/hooks/pre-bash-dangerous-guard.sh`
  - `.claude/hooks/pre-sensitive-file-guard.sh`
  - `.claude/hooks/pre-test-inline-yaml-guard.sh`
  - `.claude/hooks/pre-bash-context-mode-guard.sh`
  - `.claude/hooks/post-go-lint.sh`
  - `.claude/hooks/post-yaml-format.sh`
  - `.claude/rules/context-mode-required.md`
  - `.claude/settings.json` (last)

**Interfaces:**

- Produces in `lib.sh` (sourced as `. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"`):
  - `HOOK_REPO_ROOT`: absolute repo root, derived from `lib.sh`'s own path.
  - `hook_python ARGS…`: runs `mise -C "$HOOK_REPO_ROOT" exec -- python3 ARGS…`.
  - `tool_input_field FIELD`: reads the hook JSON on stdin and prints `tool_input[FIELD]`, empty when absent.
    - Returns 0 on success.
    - On a mise or JSON failure, prints `BLOCKED: <cause>` to stderr and returns 2. The cause includes mise's or
      python's stderr and the hint `mise install` / `mise trust`.
    - Python's stderr is never mixed into the printed value.

- [ ] **Step 1: Write `lib.sh`.** It must pass shellcheck and shfmt.

- [ ] **Step 2: Convert the three field-reading guards and the two post hooks**

  - Applies to `pre-readme-guard.sh`, `pre-bash-dangerous-guard.sh`, `pre-sensitive-file-guard.sh`,
    `post-go-lint.sh` and `post-yaml-format.sh`.
  - Replace each inline `python3 -c` parse with `field=$(tool_input_field <name> <<<"$input") || exit 2`.
  - Every block site: message to stderr, then `exit 2` instead of `exit 1`. In the dangerous guard, `block()` echoes to
    stderr.
  - Update the header comments, which say "Exit 1 blocks": the new text says exit 2 blocks and non-0/2 exits are
    failures blocked by `onFailure`.
  - Post hooks:
    - `post-go-lint.sh` runs `mise -C "$HOOK_REPO_ROOT" exec -- golangci-lint run --fix "$pkg"`.
    - `post-yaml-format.sh` runs `mise -C "$HOOK_REPO_ROOT" exec -- yamlfmt "$file_path"`.
    - Delete the Makefile version scraping.

- [ ] **Step 3: Convert `pre-test-inline-yaml-guard.sh`**

  - Run `hook_python "$hook_dir/inline_yaml_scan.py" --stdin-content >&2`.
  - rc 0 → `exit 0`.
  - rc 1 → `exit 2`; the scanner's BLOCKED text is already on stderr.
  - Any other rc → stderr `BLOCKED: inline-YAML scan failed (exit N)`, then `exit 2`.
  - Delete the missing-python3 fail-open branch and its comment.

- [ ] **Step 4: Convert `pre-bash-context-mode-guard.sh`**

  - `python3` becomes `hook_python`. It keeps its deny-JSON mechanism and fail-closed parse.
  - Replace the make patterns with:
    - allow: `mise[[:space:]]+run[[:space:]]+(build|clean)`
    - deny: `mise[[:space:]]+run[[:space:]]+(test|coverage|lint|security|vuln|gosec|trivy|gitleaks|licenses)`
    - deny: `mise[[:space:]]+(exec|x)[[:space:]].*--[[:space:]]+(go[[:space:]]+(test|vet)|golangci-lint)`
  - Update `.claude/rules/context-mode-required.md`'s "Make targets" bullet to the same task names.

- [ ] **Step 5: Lint the hooks**

  Run: `mise exec -- shellcheck .claude/hooks/*.sh && mise exec -- shfmt -d .claude/hooks/`. Expected: no output.

- [ ] **Step 6: Test every guard with piped payloads, before touching `settings.json`**

  Run from the repo root with `R=$PWD`. Each line is payload → expected exit, with stderr where it matters.

  `pre-readme-guard.sh`:
  - `{"tool_input":{"file_path":"$R/README.md"}}` → 2, stderr `BLOCKED`
  - `$R/docs/x.md` → 0
  - `{"tool_input":{}}` → 0 (Review Focus 3)
  - `not json` → 2

  Run the same README payload from `cd internal` and from `cd /tmp`, invoking the guard by absolute path → 2 (Review
  Focus 1).

  Run it with `env PATH=/usr/bin:/bin` → 2, with stderr mentioning `mise` (Review Focus 2).

  `pre-bash-dangerous-guard.sh`:
  - `git commit --no-verify -m x` → 2
  - `git push --force` → 2
  - `git status` → 0
  - `{"tool_input":{"command":""}}` → 0

  `pre-sensitive-file-guard.sh`:
  - `.env` → 2
  - `docs/x.md` → 0

  `pre-test-inline-yaml-guard.sh`:
  - A Write payload for `$R/internal/x_test.go` whose `content` holds a backtick Go raw string containing
    `name: x\nruns:\n  using: node20\n` → 2
  - The same with plain Go content → 0
  - A non-test `.md` file → 0

  `pre-bash-context-mode-guard.sh`:
  - `mise run test` → stdout contains `"permissionDecision":"deny"`
  - `mise exec -- go test ./...` → deny
  - `mise run build` → no deny output

- [ ] **Step 7: Edit `.claude/settings.json`**

  - Every hook `command` becomes `${CLAUDE_PROJECT_DIR}/.claude/hooks/<name>.sh`.
  - The five PreToolUse guard entries gain `"onFailure": "block"`. The two PostToolUse hooks don't.

  Then run `hook_python -m json.tool .claude/settings.json >/dev/null`. Expected: exit 0.

  Run `rg -n '"command": "\.claude' .claude/settings.json`. Expected: no matches.

- [ ] **Step 8: Confirm the live session still works**

  Settings reload in the running session. After a few seconds:
  - A plain Bash `git status` succeeds.
  - An Edit to a scratch file under `docs/superpowers/` succeeds.
  - A Bash `git commit --dry-run --no-verify -m x` is blocked with the dangerous guard's message. A dry run changes
    nothing even if the guard let it through.
  - Never test the README guard live: Step 6 covers it with piped payloads.

  If tool calls are wedged, repair through `ctx_execute`; the context-mode tools aren't matched by these hooks.

### Task 8: Workflows and Renovate

**Files:**

- Modify: `.github/workflows/ci.yml`, `.github/workflows/security.yml`, `.github/workflows/release.yml`,
  `.github/renovate.json`
- Create: `.github/workflows/renovate-artifacts.yml`

**Interfaces:**

- Consumes: tasks `coverage-check`, `test-race`, `licenses`, `lint`, `vuln`, `gitleaks`, `release-publish`, and the
  Task 1 tool keys.

Each mise-action step uses the SHA and `version` from Global Constraints. Keep every existing job id and `name:`,
because they are the required checks. Add `persist-credentials: false` to every checkout that doesn't need the token.

- [ ] **Step 1: `ci.yml`**

  `test` job:
  - Delete `setup-go`, the golangci-lint action, `setup-node`, and the eclint install and check steps.
  - Add mise-action with `cache_key_prefix: mise-test`.
  - Job env: `MISE_ENABLE_TOOLS: go,aqua:google/osv-scanner`.
  - Steps:
    - `make test-coverage-check` becomes `mise run coverage-check`.
    - Sonar stays unchanged.
    - `make test-race` becomes `mise run test-race`.
    - Delete the `make test-property` step.
    - `make licenses` becomes `mise run licenses`.
    - The `go run .` generation and upload steps stay unchanged.

  New `lint` job (`name: Lint`, `contents: read`, `timeout-minutes: 15`), modelled on `a`'s:
  - Env: `MISE_ENABLE_TOOLS: go,python,aqua:golangci/golangci-lint,aqua:j178/prek,aqua:google/yamlfmt,aqua:rvben/rumdl,`
    followed by `aqua:mvdan/sh,aqua:koalaman/shellcheck,aqua:rhysd/actionlint,aqua:editorconfig-checker/editorconfig-checker`,
    as one line in the file.
  - Steps:
    1. mise-action with `cache_key_prefix: mise-lint`.
    2. `golangci/golangci-lint-action@ba0d7d2ec06a0ea1cb5fa41b2e4a3ab91d21278a # v9.3.0` with `install-mode: none` and
       `args: --fix=false`.
    3. `mise run lint` with `SKIP: golangci-lint`.
  - Keep `a`'s explanatory comments.

- [ ] **Step 2: `security.yml`**

  - `govulncheck` job: mise-action with `MISE_ENABLE_TOOLS: go,aqua:google/osv-scanner`, then `mise run vuln`.
  - `trivy` job: mise-action with `MISE_ENABLE_TOOLS: aqua:aquasecurity/trivy`.
    - Run `trivy fs --format sarif --output trivy-results.sarif --severity CRITICAL,HIGH,MEDIUM .`.
    - The upload-sarif step stays unchanged.
    - Run `trivy fs --format github --output dependency-results.sbom.json .`.
    - Submit with
      `gh api --method POST "repos/$GITHUB_REPOSITORY/dependency-graph/snapshots" --input dependency-results.sbom.json`,
      with env `GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}`.
  - `secrets` job: mise-action with `MISE_ENABLE_TOOLS: aqua:gitleaks/gitleaks`, then `mise run gitleaks`. Delete the
    action's env block.
  - `docker-security`:
    - Delete `setup-go`.
    - Add mise-action with `MISE_ENABLE_TOOLS: go,aqua:aquasecurity/trivy`.
    - Replace the image scan with `trivy image --format sarif --output trivy-docker-results.sarif gh-action-readme:test`.
  - `dependency-review` stays unchanged.
  - Every cache-using job gets its own `cache_key_prefix`.

- [ ] **Step 3: `release.yml`**

  - Job env: `MISE_ENABLE_TOOLS: go,aqua:goreleaser/goreleaser,aqua:sigstore/cosign,aqua:anchore/syft,aqua:google/osv-scanner`.
  - Steps: checkout (keep `fetch-depth: 0`, add `persist-credentials: false`), mise-action with `cache: false`, buildx,
    ghcr login, then `mise run release-publish`. Keep the existing `GITHUB_TOKEN`, `COSIGN_PRIVATE_KEY` and
    `COSIGN_PASSWORD` env.
  - Delete `setup-go`, the licence step, cosign-installer, download-syft and goreleaser-action.

- [ ] **Step 4: `renovate-artifacts.yml`**

  - Copy `a`'s file, minus every THIRD_PARTY_NOTICES step and mention: here the license file isn't committed.
  - Delete the `MISE_ENABLE_TOOLS` env, since nothing is installed.
  - Commit message: `chore(deps): regenerate mise.lock`.
  - `git add mise.lock` only.

- [ ] **Step 5: `renovate.json`**

  - Delete the `customManagers` block.
  - Add `"gitIgnoredAuthors": ["189535814+fiximus@users.noreply.github.com"]`.

- [ ] **Step 6: Verify**

  - Run: `mise exec -- prek run actionlint check-yaml --files .github/workflows/*.yml`. Expected: Passed.
  - Run: `mise exec -- prek run pretty-format-json --files .github/renovate.json`. Expected: Passed.
  - Run:
    `rg -n 'setup-go|setup-node|goreleaser-action|cosign-installer|download-syft|trivy-action|gitleaks-action|govulncheck-action|eclint|\bmake ' .github/`.
    Expected: no matches.
  - Run: `rg -n 'version:' .github/workflows/`. Expected: only mise-action `version: 2026.12.14` lines.

### Task 9: Docs and skills

**Files:**

- Modify:
  - `CLAUDE.md`, `CONTRIBUTING.md`, `.github/contributing.md`
  - `docs/development.md`, `docs/security.md`, `docs/installation.md`, `docs/COMMIT_MESSAGES.md`,
    `docs/audit/arch-profile.md`
  - `.serena/project.yml`, `sonar-project.properties`, `.golangci.yml` (comment on line 14 only)
  - `.claude/rules/commit-message-limits.md` ("Commitlint" becomes "committed (`committed.toml`)")
  - `.claude/skills/coverage-check/SKILL.md`, `.claude/skills/mutation-pkg/SKILL.md`, `.claude/skills/security-scan/SKILL.md`

- Not modified: `README.md`, `docs/audit/findings/resolved.jsonl`, `CHANGELOG.md`

- [ ] **Step 1: Replace every `make <target>`**

  | make target | mise replacement |
  | ----------- | ---------------- |
  | `test`, `test-quick` | `mise run test` |
  | `test-race` | `mise run test-race` |
  | `test-coverage`, `test-coverage-html` | `mise run coverage` |
  | `test-coverage-check` | `mise run coverage-check` |
  | `test-mutation*` | `mise run test-mutation` |
  | `test-property*` | `mise run test-property` |
  | `lint` | `mise run lint` |
  | `editorconfig` | `mise exec -- prek run editorconfig-checker --all-files` |
  | `config-verify` | `mise run lint-config` |
  | `format`, `format-yaml` | `mise run format` |
  | `security`, `audit` | `mise run security` |
  | `vulncheck` | `mise run vuln` |
  | `devtools` | `mise install` |
  | `pre-commit-install` | the Task 5, Step 4 install command |
  | `pre-commit-update` | (delete the line) |
  | `help` | `mise tasks ls` |
  | `run` | `go run .` |
  | `example`, `readme` | `mise run readme` |
  | other targets | same name, under `mise run` |

  Also rename the replaced tools wherever docs describe them:
  - govulncheck and Nancy become osv-scanner.
  - go-licenses becomes osv-scanner plus `go list`.
  - commitlint becomes committed.
  - markdownlint-cli2 becomes rumdl.
  - eclint becomes editorconfig-checker.

  In `CLAUDE.md`:
  - The threshold now lives in `.mise/tasks/coverage-check`.
  - "the Makefile is the source of truth for targets" becomes `mise.toml` / `.mise/tasks/`.

- [ ] **Step 2: Rewrite the setup section of `docs/development.md`**

  Cover: install mise, `mise trust`, `mise install`, the hook install command, `mise tasks ls`. Add one paragraph that
  `mise.lock` must be regenerated (`mise lock`) after a version change, and that `renovate-artifacts.yml` needs the
  `FIXIMUS_TOKEN` secret.

- [ ] **Step 3: Verify**

  Run:

  ```bash
  rg -n '\bmake (test|lint|build|licenses|security|coverage|format|clean|deps|pre-commit|devtools|readme|example|config-verify|vulncheck|gosec|trivy|gitleaks|audit|help|run|editorconfig)\b' -g '!README.md' -g '!CHANGELOG.md' -g '!docs/audit/findings/**' -g '!docs/superpowers/**' .
  ```

  Expected: no matches.

  Run: `rg -n -i 'commitlint|go-licenses|govulncheck|eclint|markdownlint-cli2|nancy' -g '!README.md' -g '!CHANGELOG.md' -g '!docs/audit/**' -g '!docs/superpowers/**' .`
  Expected: matches only where the text explains the replacement.

  Run: `SKIP=golangci-lint mise run lint`. Expected: Passed.

### Task 10: Commit, push, prove Renovate, CI loop

- [ ] **Step 1: Full local gate**

  Run `mise run lint`, `mise run test-race`, `mise run coverage-check`, `mise run licenses` and `mise run security`.
  Expected: all pass. Fix anything that fails, in its owning task's terms.

- [ ] **Step 2: Commit in this order, each staged by explicit paths**

  Before each commit, run `git status --short` and `git diff --cached --stat`. The staged set must match the message.

  The hooks group goes first: prek refuses to run with an unstaged `.pre-commit-config.yaml`.

  1. `build(hooks): run git hooks through prek with mise-pinned tools and committed`: `.pre-commit-config.yaml`,
     `committed.toml`, `.commitlintrc.json`.
  2. `build(tooling): pin every tool in mise.toml and replace the Makefile with mise tasks`: `mise.toml`,
     `mise.lock`, `.mise/tasks/*`, `Makefile`, `scripts/gen-third-party-licenses.go`, `scripts/release.sh`,
     `.goreleaser.yaml`, `.gitignore`.
  3. `fix(lint): resolve golangci-lint 2.16.0 findings`: the Task 6 Go files.
  4. `ci: install tools with mise-action and run mise tasks in every workflow`: `.github/workflows/*`,
     `.github/renovate.json`.
  5. `fix(claude): route hooks through mise, block with exit 2 and fail closed`: `.claude/hooks/*`,
     `.claude/settings.json`, `.claude/rules/*`, `.claude/skills/*`.
  6. `docs: replace make with mise tasks across docs`: Task 9 docs, the spec and this plan.

  If a hook fails, fix the cause, re-stage, and commit again: a new commit attempt, never `--amend` after a push.

- [ ] **Step 3: Prove Renovate can update every `mise.toml` tool**

  Run Renovate locally against the now-tracked files:
  `docker run --rm -v "$PWD":/usr/src/app -w /usr/src/app -e LOG_LEVEL=debug -e LOG_FORMAT=json -e RENOVATE_GITHUB_COM_TOKEN="$(gh auth token)" ghcr.io/renovatebot/renovate:45.44.5 --platform=local --dry-run=lookup`.
  If git refuses the mounted repo, add a `safe.directory` override via `GIT_CONFIG_*` env.

  Parse the `packageFiles with updates` record. Expected:
  - The `mise` manager lists `mise.toml`, with `lockFiles` containing `mise.lock`.
  - All 19 `[tools]` entries appear as deps, each with a `datasource` and no `skipReason`.
  - The gomod manager lists the `toolchain` dep.
  - The github-actions manager lists the `jdx/mise-action` `version` dep.

  If any entry is skipped or unmatched, fix its `mise.toml` form (and re-run `mise lock`). Commit that as
  `build(tooling): make every mise.toml entry updatable by Renovate`, then re-run this step.

- [ ] **Step 4: Push**

  Run: `git push -u origin feat/move-to-mise-managed-tooling`.

- [ ] **Step 5: Open a draft PR, only with the maintainer's explicit yes**

  CI triggers only on PRs to `main`. Run: `gh pr create --draft --base main`. Title: commit 2's subject. Body: what
  changed and the two maintainer actions: add `FIXIMUS_TOKEN`, update README.md's `make` references. No
  session links, no attribution.

- [ ] **Step 6: CI loop**

  Watch with `gh pr checks --watch` through `ctx_execute`. For each failure, read `gh run view <id> --log-failed`
  through `ctx_execute`, fix it in a new commit with a conventional message, and push. Repeat until every check is
  green: CI test, Lint, PR Lint, CodeQL, Security jobs and SonarCloud.

  Report `release.yml` and `renovate-artifacts.yml` as verified locally only (spec Constraints).
