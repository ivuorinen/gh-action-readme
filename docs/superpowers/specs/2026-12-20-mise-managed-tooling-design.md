# Move to mise-managed tooling — design

Date: 2026-12-20. Branch: `feat/move-to-mise-managed-tooling`.

## Intent

`make lint` and CI ran different golangci-lint versions: the pre-commit
golangci-lint hook runs whatever binary is on `PATH` (2.15.0 on the
maintainer's machine), while `ci.yml` pins v2.16.0 in the action. New rules in
2.16.0 failed CI and passed locally.

The root cause is that tool versions live in four places that already disagree
(the Makefile, `.pre-commit-config.yaml` revs, workflow `with:` inputs, and
`.claude/hooks/*.sh`; editorconfig-checker is v3.11.3 in the Makefile and
v4.0.2 in pre-commit). The fix is one source of truth: `mise.toml` pins every
tool, and local tasks, git hooks and CI all run those binaries through mise.

The reference implementation is the maintainer's `ivuorinen/a` repository:
`mise.toml` + `mise.lock`, bash file tasks in `.mise/tasks/`, prek with
`repo: builtin` and `repo: local` hooks that call `mise exec --`, and
workflows that install with `jdx/mise-action`.

## Goals

- `mise.toml` is the only place a tool version is pinned. Go is the one
  exception: mise reads it from `go.mod`'s `toolchain` line.
- Every tool comes from a prebuilt release binary (mise `aqua:` or `github:`
  backend, or a `core:` runtime's official prebuilt distribution). Nothing is
  compiled from source as part of installing or running a tool.
- The Makefile is replaced by bash file tasks in `.mise/tasks/`, written like
  `a`'s.
- The git hooks, `mise run lint` and CI's lint job run the same binaries at the
  same versions.
- CI installs tools with the official `jdx/mise-action`.
- CI is green on the branch, which includes fixing whatever golangci-lint
  2.16.0 reports.

## Non-goals

- Changing what any linter enforces, other than through the tool swaps listed
  under "Decided". Existing hook args, excludes and config files are kept.
- Changing workflows whose tooling is bundled in an action rather than a
  binary we install: CodeQL (`ivuorinen/actions/codeql-analysis`), PR Lint
  (`ivuorinen/actions/pr-lint`, MegaLinter), stale, sync-labels,
  dependency-review, and the SonarCloud scan action. `a` keeps these the same
  way. The Sonar scanner CLI is not published as a GitHub release.
- Adding new checks `a` has that this repo does not (gobco, cross-compile).
- The Claude MCP servers (maintainer's decision): `.mcp.json` (context7 via
  `npx`) and `.claude/hooks/github-mcp-server.sh` (Docker image) are left
  unchanged.

## Anti-goals

- Any tool installed through mise's `go:`, `cargo:` or another build-from-source
  backend.
- A version string for a tool anywhere outside `mise.toml` (workflows, hook
  config, scripts, `.claude/hooks`, docs that would go stale).
- `mise run lint` passing locally while CI's lint job fails on the same tree.

## Constraints

- **Runner and system tools are not pinned:** bash, coreutils, git, curl,
  docker/buildx, and `gh` on the GitHub runner image. They are part of the
  platform the tasks run on, not dependencies the repo chooses.
- **README.md is protected** (`.claude/rules/readme-protection.md`), but the
  maintainer allowed edits for this work (2026-12-21). Its four `make`
  references are updated with the docs. Never run the `readme` task, since it
  may write the root README.
- **Commits and push (approved by the maintainer):** once local checks
  pass, commit in logical groups (tooling and tasks, hooks, workflows and
  Renovate, Claude tooling and docs, golangci-lint fixes), each staged by
  explicit path. Then push `feat/move-to-mise-managed-tooling` and fix CI
  failures until every workflow is green. Do not open a PR unless asked.
- **Pushing alone runs no CI:** `ci.yml`, `security.yml`, `codeql.yml` and
  `pr-lint.yml` run only on `push` to `main` and on `pull_request` to `main`,
  so CI needs a (draft) PR. Opening one waits for the maintainer's explicit
  yes.
- **Some workflows can't be exercised from this branch:** `release.yml`
  runs on `v*.*.*` tags and `renovate-artifacts.yml` on `renovate/**`
  pushes. They are verified locally only: actionlint, plus
  `goreleaser check` and `goreleaser build --snapshot` for the release
  path. Their first real run is the next tag and the next Renovate branch.
  Commit hooks always run; no `--no-verify`, no force-push, and no
  attribution trailers.
- **Repo rules still apply:** EditorConfig, line length 120, and function
  complexity 10 for any Go code touched by the lint fixes.

## Approaches considered

For the four tools that publish no prebuilt release binary, the maintainer
chose:

| Tool | Options considered | Chosen |
| ---- | ------------------ | ------ |
| govulncheck | osv-scanner; compile via `go:` backend; drop and rely on trivy | **osv-scanner**: prebuilt, embeds the govulncheck library and runs Go call analysis by default when `go` is on `PATH` |
| go-licenses | osv-scanner allowlist + `go list` notices; compile via `go:`; notices only | **osv-scanner `--licenses=<allowlist>`** (deps.dev data) for the check, and a `go list -deps` task for `THIRD_PARTY_LICENSES.md` |
| commitlint (Node) | `committed` binary; node + npm commitlint; drop commit-msg linting | **crate-ci/committed** (`aqua:crate-ci/committed`) |
| lockfile | `mise.lock` + regen workflow; lockfile only; none | **`mise.lock` + `renovate-artifacts.yml`**, as in `a` |

Not a choice: goimports has no binary, but `.golangci.yml` already enables the
`goimports` formatter with `local-prefixes`, so `golangci-lint fmt` replaces
the separate `goimports` call. markdownlint-cli2 needs Node, so it is replaced
with rumdl as in `a`; rumdl reads `.markdownlint.json`.

## Decided

### `mise.toml`

- Structure and comments follow `a`'s `mise.toml`: grouped `[tools]` with a
  comment on why each tool is there, and
  `[settings] idiomatic_version_file_enable_tools = ["go"]`.

- Tools and backends:

  | Tool | Backend | Used by |
  | ---- | ------- | ------- |
  | golangci-lint | aqua | lint hook, CI lint job, `.claude/hooks/post-go-lint.sh` |
  | gosec | aqua (`aqua:securego/gosec`) | `gosec` task |
  | gremlins | `github:go-gremlins/gremlins` (not in aqua) | `test-mutation` task |
  | go-mod-upgrade | aqua (`aqua:oligot/go-mod-upgrade`) | `deps-update` task |
  | osv-scanner | aqua | `vuln`, `licenses` tasks |
  | editorconfig-checker | registry default (github) | hook |
  | yamlfmt | aqua | hook, `format` task, `.claude/hooks/post-yaml-format.sh` |
  | rumdl | aqua | hook |
  | shfmt, shellcheck | aqua | hooks |
  | actionlint | aqua | hook |
  | committed | aqua | commit-msg hook |
  | python | core (prebuilt python-build-standalone) | `no-inline-yaml-in-tests` hook, `.claude/hooks` that call python3 |
  | prek | aqua | git hooks, `lint` task |
  | gitleaks, trivy | aqua | `gitleaks`, `trivy` tasks, `security.yml` |
  | goreleaser, cosign, syft | aqua | `release`, `release-publish` tasks, `release.yml` |

- **Explicit backends, so Renovate can update every entry** (maintainer's
  requirement, added 2026-12-21):
  - Every tool is written as `"aqua:owner/repo" = "X.Y.Z"`, except two.
    gremlins, which aqua lacks, is
    `"github:go-gremlins/gremlins" = { version = "X.Y.Z", version_prefix = "v" }`.
    python stays the core short name.
  - Renovate's mise manager maps `aqua:` to the github-tags datasource and strips
    the `v` on both sides.
  - For `github:` it compares the pinned value against release tags verbatim,
    unless `version_prefix` is set. Without the prefix, `0.9.2` and `v0.9.2`
    would not match.
  - Short names would make Renovate resolve each tool through its bundled copy
    of the mise registry, which prefers the `github:` backend and hits the same
    prefix problem.
  - `MISE_ENABLE_TOOLS` lists these same full names.

- **Versions:** keep each currently pinned version. Where two pins disagree,
  take the newer. Tools new to the repo (osv-scanner, rumdl, committed, prek,
  python, syft) get their latest release at implementation time.

- `mise.lock` is generated with `mise lock` and committed. It covers the same
  platforms `a`'s lock covers. CI installs with `--locked`.

### Tasks (`.mise/tasks/`, flat names like `a`)

Each task is an executable bash file with `#MISE description="…"`,
`set -euo pipefail`, and a comment explaining anything non-obvious (as in `a`).

| Task | Replaces | Does |
| ---- | -------- | ---- |
| `build` | `build` | `go build -o gh-action-readme .` |
| `clean` | `clean` | remove `dist/`, binary, coverage files |
| `readme` | `readme`, `example` | `go run . gen --config config.yml --output-format=md` |
| `test` | `test`, `test-quick` | `go test ./...` (property tests are already part of `./...`) |
| `test-race` | `test-race` | `go test -race ./...` |
| `test-property` | `test-property*` | the two `-run ".*Properties"` runs |
| `test-mutation` | `test-mutation*` | both gremlins runs, same flags as today |
| `coverage` | `test-coverage`, `test-coverage-html` | writes `coverage.out` and `coverage.html`, prints the summary and per-function table; no browser opening |
| `coverage-check` | `test-coverage-check` | gate at 72.0, compared with awk (drops the `bc` dependency); threshold defined once in this file |
| `lint` | `lint`, `editorconfig` | `prek run --all-files` |
| `lint-config` | `config-verify` | `golangci-lint config verify --verbose` |
| `format` | `format`, `format-yaml` | `golangci-lint fmt` then `yamlfmt .` |
| `licenses` | `licenses` | osv-scanner license allowlist check, then regenerate `THIRD_PARTY_LICENSES.md` from `go list -deps` module dirs (the approach of `a`'s `notices` task) |
| `security` | `security` | `#MISE depends=[…]` on `vuln`, `gosec`, `trivy`, `gitleaks` |
| `vuln` | `vulncheck` | `osv-scanner scan source -r .` |
| `gosec` | `gosec` | `gosec ./...` |
| `trivy` | `trivy` | `trivy fs . --severity HIGH,CRITICAL` |
| `gitleaks` | `gitleaks` | `gitleaks git --verbose` (`detect` is deprecated) |
| `deps-check` | `deps-check` | `go list -u -m all` |
| `deps-update` | `deps-update` | `go-mod-upgrade` then `go mod tidy` |
| `deps-update-all` | `deps-update-all` | `go get -u ./...` then `go mod tidy` |
| `release` | — | `goreleaser release --clean --snapshot` |
| `release-publish` | `release.yml`'s goreleaser-action | `goreleaser release --clean` |

Dropped without a replacement task: `help` (`mise tasks ls`), `devtools`
(`mise install`), `editorconfig-fix` (it only ran the check), `audit`
(`security` plus a module listing), `run` (`go run .`), `pre-commit-install`
(`prek install`, see hooks), and `pre-commit-update` (no hook revs left to
update).

The license allowlist (`Apache-2.0,BSD-2-Clause,BSD-3-Clause,ISC,MIT,MPL-2.0,Unlicense,0BSD`)
moves into the `licenses` task unchanged. The output file keeps its name
`THIRD_PARTY_LICENSES.md`, stays gitignored, and keeps the format GoReleaser
packs. `scripts/gen-third-party-licenses.go` and the `.licenses-tmp`
gitignore entry are deleted.

### Git hooks (`.pre-commit-config.yaml`, run by prek)

- No versions pinned in the file; a header comment says why (as in `a`).
- `default_install_hook_types: [pre-commit, commit-msg]` so a plain
  `prek install` installs both hooks.
- `repo: builtin` for every current pre-commit-hooks hook, with its current args
  and excludes (all exist as prek 0.6.x builtins, `pretty-format-json`
  included).
- `repo: local` hooks, each `entry: mise exec -- <tool>` with
  `language: system`, replacing the remote repos: go-mod-tidy, golangci-lint
  (`run`, fix comes from `.golangci.yml`), yamlfmt, rumdl (`check --fix`),
  editorconfig-checker, shfmt, shellcheck, actionlint (keeps
  `-shellcheck=`), no-inline-yaml-in-tests (`mise exec -- python3 …`),
  committed (commit-msg stage).
- The TekWizely go-imports hook is dropped: golangci-lint's goimports
  formatter covers it.
- `committed.toml` replaces `.commitlintrc.json`, with these settings:
  `style = "conventional"`, `allowed_types` (the same 11 types),
  `subject_length = 100`, `line_length = 100` (config-conventional's body and
  footer limit), `subject_capitalized = false`, `subject_not_punctuated = true`,
  and `imperative_subject = false` (commitlint did not enforce it).
- Found while testing the rules (2026-12-21, committed 1.1.12): committed
  does not count a line's last word against `subject_length` or
  `line_length`, so a header of 101 or more characters that ends in one long
  word passed, where commitlint's `header-max-length` rejected it. committed's
  own `hard_line_length = 100` counts every character and restores the
  100-character header limit exactly, so `committed.toml` sets it too.
  Remaining deviation: commitlint exempted body and footer lines containing a
  URL or a trailer email from its 100-character limit, and `hard_line_length`
  does not, so a body line holding a URL longer than 100 characters is now
  rejected. Accepted: it fails loudly, and none of the last 50 commits trip it.

### Workflows

- Every job that runs a tool uses `jdx/mise-action`, pinned by SHA like `a`
  (v5.6.2, `409a78585f16b1cb5a75497118d8054c35839b01` at the time of writing).
  The same `version:` of mise goes in every workflow, and each job sets
  `MISE_ENABLE_TOOLS` to only the tools it calls. Test and lint jobs use
  `cache_key_prefix`. Jobs holding write tokens (release, renovate-artifacts)
  use `cache: false`.
- `actions/setup-go` and `actions/setup-node` are removed everywhere. Go comes
  from mise.
- `ci.yml`:
  - `test` job runs `mise run coverage-check`, Sonar (unchanged),
    `mise run test-race`, `mise run licenses`, and the existing `go run . gen …`
    steps.
  - `make test-property` is dropped from CI: property tests already run inside
    `coverage-check` and `test-race`.
  - A new `lint` job, as in `a`: golangci-lint-action with
    `install-mode: none` and `args: --fix=false` (for its PR annotations), then
    `mise run lint` with `SKIP: golangci-lint`.
  - eclint is removed; editorconfig-checker runs as a hook.
- `security.yml`:
  - govulncheck job → `mise run vuln`.
  - trivy job → mise trivy writing SARIF (`CRITICAL,HIGH,MEDIUM`), uploaded by
    `github/codeql-action/upload-sarif` as now. The dependency-graph step
    becomes trivy `--format github` output submitted with `gh api` to the
    dependency-graph snapshots endpoint.
  - secrets job → `mise run gitleaks`.
  - docker-security job: Go from mise; mise trivy scans the image.
- `release.yml`: mise-action with `MISE_ENABLE_TOOLS: go,goreleaser,cosign,syft,osv-scanner`.
  cosign-installer, sbom-action/download-syft, setup-go and goreleaser-action
  are replaced by `mise run release-publish`. The separate
  "Generate third-party licence notices" step is removed; GoReleaser's
  `before.hooks` runs `mise run licenses` (replacing `make licenses`).
  Buildx and ghcr login actions stay.
- `renovate-artifacts.yml`: new, copied from `a`, regenerating only
  `mise.lock` (`THIRD_PARTY_LICENSES.md` is not committed here). It needs a
  `FIXIMUS_TOKEN` secret, which the maintainer adds to this repository.

### Renovate

- Remove the Makefile `customManagers` regex entry. Renovate's built-in mise
  manager reads `mise.toml` and updates `mise.lock`.
- Add `gitIgnoredAuthors` for the fiximus bot email, as in `a`, so Renovate
  keeps rebasing branches the regen workflow pushed to.
- The mise version in each `jdx/mise-action` `with: version:` is updated by
  Renovate's github-actions manager, which maps that input to jdx/mise
  releases.
- Go is updated through `go.mod` by the gomod manager. `renovate-artifacts.yml`
  then regenerates `mise.lock`.
- **Proof:** run Renovate locally against the working tree
  (`--platform=local --dry-run=lookup`, in the `ghcr.io/renovatebot/renovate`
  image). Every `[tools]` entry must appear as a mise dependency with a
  datasource and no `skipReason`, and `mise.lock` must be listed as its lock
  file.

### Claude Code tooling and docs

- `.claude/hooks/post-go-lint.sh` and `post-yaml-format.sh` call
  `mise exec -- golangci-lint` / `mise exec -- yamlfmt` instead of
  `go run module@version` with versions scraped from the Makefile.
- Every other `.claude/hooks` script that runs an external tool goes through
  `mise exec --`, including the guards that parse their JSON input with
  python3 (`pre-readme-guard.sh`, `pre-bash-dangerous-guard.sh`,
  `pre-sensitive-file-guard.sh`, and any others found).
- Guards fail closed (maintainer's decision). If `mise exec -- python3`
  fails, or the input cannot be parsed, the guard blocks the action with a
  message naming the cause (mise missing, config untrusted, python not
  installed). Today three guards fail open; they change to match
  `pre-bash-context-mode-guard.sh`, which already blocks on parse failure.
- **Finding (2026-12-21): four guards have never blocked anything.**
  - `pre-readme-guard.sh`, `pre-bash-dangerous-guard.sh`,
    `pre-sensitive-file-guard.sh` and `pre-test-inline-yaml-guard.sh` signal
    a block with `exit 1` and a message on stdout.
  - Per the Claude Code hooks reference, a PreToolUse exit 1 without valid
    JSON is a non-blocking error: the tool call proceeds. Only exit 2, with
    the reason on stderr, or a JSON `permissionDecision: deny` blocks.
  - Making them fail closed therefore requires making them block at all.
    Every block site becomes `exit 2` with its message on stderr.
- **Fail closed uses Claude Code's first-class mechanism:** `"onFailure": "block"`
  on each PreToolUse guard entry in `.claude/settings.json`. It needs Claude
  Code v2.1.295 or later; v2.1.353 is installed. With it, a script that can't
  start, times out, or exits with anything but 0 or 2 blocks the call.
  Inside the scripts, a parse or mise failure exits 2 with the cause on stderr.
  A payload that parses but lacks the field still exits 0, as today.
- **Hook commands are referenced as
  `${CLAUDE_PROJECT_DIR}/.claude/hooks/<name>.sh`** instead of the current
  relative `.claude/hooks/<name>.sh`. With `onFailure: "block"`, a relative
  path breaks after a `cd` into a subdirectory: the script can't start, so
  every call would be blocked.
- **The helper runs `mise -C <repo root> exec -- python3`,** with the repo root
  derived from the helper's own location. A session `cd`'d outside the repo
  still resolves this repo's `mise.toml`.
- **Changes take effect in the running session:** both script edits and
  `settings.json` edits apply without a restart (settings after a short
  file-stability delay). So every guard script is tested with piped payloads
  before `settings.json` gains `onFailure: "block"`. A broken guard would
  otherwise block every tool call in the session doing the work. The
  context-mode tools don't pass through these hooks, so they stay available
  to repair a wedged guard.
- `.claude/hooks/pre-bash-context-mode-guard.sh` and
  `.claude/rules/context-mode-required.md` switch their `make …` patterns to
  `mise run …` equivalents. `.claude/settings.json` permission entries that
  mention `make` are updated to match.
- Skills `coverage-check`, `mutation-pkg` and `security-scan`, plus
  `CLAUDE.md`, `docs/development.md`, `CONTRIBUTING.md`,
  `.github/contributing.md`, `docs/security.md`, `docs/installation.md`,
  `docs/COMMIT_MESSAGES.md`, `docs/audit/arch-profile.md`,
  `.serena/project.yml`, `sonar-project.properties`, `.golangci.yml`,
  `.gitignore` and `.goreleaser.yaml` comments and test-file comments: every
  `make <target>` becomes `mise run <task>`.
- `docs/audit/findings/resolved.jsonl` is a historical record and is not
  edited. Neither is README.md (protected).

### `scripts/release.sh` (builder's call)

Kept, so the release procedure is unchanged. The
`npx @commitlint/cli@19.6.1 --from HEAD~10 --to HEAD` call becomes
`mise exec -- committed HEAD~10..HEAD`. Its `golangci-lint`, `goreleaser` and
`go` calls go through `mise exec --`, and the "goreleaser not found / brew
install" guidance becomes a `mise install` hint.

### README.md during lint runs (builder's call)

Today's hooks already run fixers on README.md. rumdl and prek's builtins
replace them, so README.md may draw findings it did not draw before. Before
the first full `mise run lint`, run the non-fixing forms on README.md only:
`rumdl check` without `--fix`, the builtin checks, and editorconfig-checker.
If it is clean, the fixers are no-ops on it. If anything flags it, stop and
hand the findings to the maintainer. Add no exclude and never let a fixer
rewrite it.

### Deleted

`Makefile`, `scripts/gen-third-party-licenses.go`, `.commitlintrc.json`.

### golangci-lint 2.16.0 findings

Once `mise run lint` runs 2.16.0, fix every finding it reports in the source,
never by changing `.golangci.yml`. Tests must still pass and coverage must
stay at or above 72%.

## Left to the builder

- Exact versions for newly added tools, the mise `version:` pinned in
  workflows (latest stable at implementation time), and the `mise lock`
  platform list.
- Exact osv-scanner v2 flags for the vulnerability and license scans, and
  whether the license scan needs a config override for any module deps.dev
  reports without a license.
- The exact shape of the `gh api` dependency-graph submission.
- Whether the `prek install` git hook keeps working after a prek version bump
  under mise. Install via the mise shim if the hook embeds an absolute path,
  and document the install command in `docs/development.md`.
- Ordering of the work within the commit groups listed under Constraints.
