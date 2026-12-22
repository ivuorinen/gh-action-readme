# Development Guide

Comprehensive guide for developing and contributing to gh-action-readme.

## 🚨 CRITICAL: README Protection

**NEVER overwrite `/README.md`** - The root README.md is the main project documentation.

**For testing generation commands:**

```bash
# New enhanced targeting (recommended)
gh-action-readme gen testdata/example-action/
gh-action-readme gen testdata/composite-action/action.yml

# Traditional method (still supported)
cd testdata/
../gh-action-readme gen [options]
```

## 🛠️ Development Setup

### Prerequisites

- **[mise](https://mise.jdx.dev/)** (required): installs every other tool at the version pinned in `mise.toml`, Go
  included (its version comes from the `toolchain` line in `go.mod`). Every tool is a prebuilt release binary.
- **A C compiler** (optional, for `mise run test-race`: the race detector needs cgo)
- **Docker** (optional, for containerized testing and `mise run release`)
- **Claude Code v2.1.295 or later** (optional, for the agent hooks in `.claude/settings.json`): the guards there set
  `"onFailure": "block"`, which earlier versions do not support. On those, a guard that fails to run (mise or python3
  missing, an untrusted `mise.toml`) is a non-blocking error, and the tool call goes ahead unchecked.

### Quick Start

```bash
# Clone repository
git clone https://github.com/ivuorinen/gh-action-readme.git
cd gh-action-readme

# Let mise read this repository's mise.toml, then install the pinned tools
mise trust
mise install

# Install the pre-commit and commit-msg git hooks (prek)
mise exec -- prek install --hook-command 'mise exec -- prek'

# List the tasks, then build, test and lint
mise tasks ls
mise run build
mise run test
mise run lint
```

The installed hooks start prek through `mise exec`, so a commit made from a shell without mise activated still runs the
pinned prek and tools, and a new prek version in `mise.toml` takes effect without reinstalling the hooks.

### Tool Versions

`mise.toml` is the only place tool versions live: the git hooks, the `mise run` tasks and every CI job run the binaries
it pins. `mise.lock` records each tool's download URL and checksum for every supported platform, and CI installs with
`--locked`, so after changing a version in `mise.toml` run `mise lock` and commit both files. Renovate updates the pins
in `mise.toml` and the `toolchain` line in `go.mod`; on its branches, `.github/workflows/renovate-artifacts.yml` runs
`mise lock` and pushes the regenerated lockfile, which needs the `FIXIMUS_TOKEN` repository secret.

`mise lock` records install settings exported in your shell (for example `MISE_PYTHON_PRECOMPILED_ARCH`) as options on
the tool's lock entry. CI does not set them, so it finds no matching entry and fails with "not in the lockfile". Unset
such variables before running `mise lock`.

## 🏗️ Architecture

### Core Components

- **`main.go`** - CLI with Cobra framework, enhanced gen command
- **`internal/generator.go`** - Core generation logic with custom output paths
- **`internal/config.go`** - Viper configuration (XDG compliant)
- **`internal/output.go`** - Colored terminal output with progress bars
- **`internal/apperrors/`** - Contextual error handling with suggestions
- **`internal/wizard/`** - Interactive configuration wizard
- **`internal/progress.go`** - Progress indicators for batch operations

### Template System

- **`templates/readme.tmpl`** - Default template
- **`templates/themes/`** - Theme-specific templates
  - `github/` - GitHub-style with badges
  - `gitlab/` - GitLab CI/CD focused
  - `minimal/` - Clean, concise
  - `professional/` - Comprehensive with ToC
  - `asciidoc/` - Template backing the `asciidoc` output format (not a `--theme` option)

### Testing Framework

- **`testutil/`** - Comprehensive testing utilities
- **`testdata/`** - Test fixtures and sample actions
- **Table-driven tests** - Consistent testing patterns
- **Mock implementations** - Isolated unit tests

## 🧪 Testing Strategy

### Running Tests

```bash
# All tests
mise run test

# With coverage (writes coverage.out and coverage.html)
mise run coverage

# Coverage gate (fails below 72.0%)
mise run coverage-check

# Specific package
go test ./internal/generator

# Verbose output
go test -v ./...

# Race condition detection
mise run test-race

# The Claude Code Bash guard in .claude/hooks (Python, not part of `mise run test`)
mise run test-hooks
```

With mise activated in your shell, `go` is the version pinned for this repository; otherwise prefix the `go` commands
with `mise exec --`.

### Test Types

**Unit Tests** (`*_test.go`):

```bash
go test ./internal        # Core logic tests
go test ./testutil        # Test framework tests
```

**Integration Tests** (`*_integration_test.go`):

```bash
go test -tags=integration ./...
```

**Comprehensive Tests** (`comprehensive_test.go`):

```bash
go test ./internal -run Comprehensive
```

### Testing Best Practices

1. **Use testutil framework** for consistent test patterns
2. **Table-driven tests** for multiple scenarios
3. **Mock external dependencies** (GitHub API, filesystem)
4. **Test error conditions** and edge cases
5. **Verify thread safety** with race detection

### Test Coverage

Current coverage: **51.2%** overall

- **Cache module**: 91.4%
- **Errors module**: 91.5%
- **Git detector**: 78.4%
- **Validation**: 76.2%

Target: **>80%** coverage for all new code

## 🔧 Build System

### mise Tasks

Each task is a script in `.mise/tasks/`; `mise tasks ls` lists them with their descriptions.

```bash
# Building
mise run build            # Build binary
mise run clean            # Clean build, release and coverage artifacts
mise run release          # Rehearse a release with GoReleaser (snapshot, nothing published)

# Testing
mise run test             # Run all tests
mise run test-race        # Run all tests under the race detector
mise run test-property    # Run only the property-based tests, verbosely
mise run test-mutation    # Run gremlins mutation tests
mise run test-hooks       # Test the guard that checks Claude Code's Bash commands
mise run coverage         # Run tests with coverage
mise run coverage-check   # Fail below the coverage threshold

# Code quality
mise run lint             # Run the pre-commit hooks on all files (not commit-msg)
mise run lint-config      # Validate .golangci.yml
mise run format           # Format Go and YAML files

# Security
mise run security         # Run all security scans
mise run vuln             # Check dependencies for known vulnerabilities (osv-scanner)
mise run licenses         # Check dependency licenses; regenerate THIRD_PARTY_LICENSES.md

# Dependencies
mise run deps-check       # Check outdated dependencies
mise run deps-update      # Interactive dependency updates
mise run deps-update-all  # Update every dependency
```

### Build Configuration

```bash
# Build with version info
go build -ldflags "-X main.version=v1.0.0 -X main.commit=$(git rev-parse HEAD)"

# Cross-platform builds (handled by GoReleaser)
GOOS=linux GOARCH=amd64 go build
GOOS=darwin GOARCH=arm64 go build
GOOS=windows GOARCH=amd64 go build
```

## 📝 Code Style & Quality

### Linting Configuration

- **golangci-lint** with 35+ enabled linters
- **EditorConfig** compliance required
- **Git hooks** (prek, `.pre-commit-config.yaml`) for automated checking
- **Zero linting violations** policy

### Code Quality Standards

- ✅ **Cyclomatic complexity** <10 for all functions
- ✅ **Test coverage** >80% for critical modules
- ✅ **Error handling** for all possible errors
- ✅ **Documentation** for all exported functions
- ✅ **Thread safety** for concurrent operations

### Formatting Rules

```bash
# Auto-format code
mise run format

# Check formatting without rewriting files
mise exec -- golangci-lint fmt --diff
```

## 🔄 Adding New Features

### New Theme

1. Create `templates/themes/THEME_NAME/readme.tmpl`
2. Add theme and template-path constants in `appconstants/themes.go`
3. Add an entry to the `themeTemplates` map in `internal/config.go`
4. Update `configThemesHandler()` in `cmd_config.go`
5. Add tests and documentation

### New Output Format

1. Add constant to `generator.go`
2. Add a case to the format switch in `generateByFormat()` (`internal/generator.go`)
3. Implement `generate[FORMAT]()` method
4. Update CLI help and documentation

### New CLI Command

1. Add command in `main.go` using Cobra
2. Implement handler function
3. Add flags and validation
4. Write tests and update documentation

### New Template Functions

Add to `templateFuncs()` in `internal/template.go`:

```go
"myFunction": func(input string) string {
    // Implementation
    return processed
},
```

## 🚀 Performance Optimization

### Profiling

```bash
# CPU profiling
go test -cpuprofile=cpu.prof -bench=.
go tool pprof cpu.prof

# Memory profiling
go test -memprofile=mem.prof -bench=.
go tool pprof mem.prof

# Benchmark testing
go test -bench=. -benchmem
```

### Performance Guidelines

- **Use sync.Pool** for frequently allocated objects
- **Implement caching** for expensive operations
- **Minimize memory allocations** in hot paths
- **Concurrent processing** for I/O bound operations
- **Profile before optimizing**

## 🔐 Security Practices

### Security Scanning

```bash
mise run security       # Run all scans
mise run vuln           # Go vulnerabilities (osv-scanner)
mise run gosec          # Go source scan
mise run trivy          # Filesystem scan (fails on HIGH or CRITICAL)
mise run gitleaks       # Secrets detection (secrets redacted in the output)
```

### Secure Coding

- **Validate all inputs** especially user-provided data
- **Use secure defaults** for all configurations
- **Sanitize file paths** to prevent directory traversal
- **Handle secrets safely** never log or expose tokens
- **Regular dependency updates** with security patches

### GitHub Token Handling

```go
// ❌ Wrong - logging token
log.Printf("Using token: %s", token)

// ✅ Correct - masking sensitive data
log.Printf("Using token: %s", maskToken(token))

func maskToken(token string) string {
    if len(token) < 8 {
        return "***"
    }
    return token[:4] + "***" + token[len(token)-4:]
}
```

## 📚 Documentation

### Documentation Standards

- **godoc comments** for all exported functions
- **README updates** for user-facing changes
- **CHANGELOG entries** following Keep a Changelog format
- **Architecture Decision Records** for significant changes

### Writing Guidelines

```go
// Package generator provides core documentation generation functionality.
//
// The generator processes GitHub Action YAML files and produces formatted
// documentation in multiple output formats (Markdown, HTML, JSON, AsciiDoc).
package generator

// RenderReadme renders documentation for an action using the given template
// options, returning the formatted output as a string.
//
// The action argument is the parsed action data (typically a *TemplateData or
// *ActionYML). TemplateOptions selects the template file and output format.
//
// Parameters:
//   - action: Parsed action data passed to the template
//   - opts:   Template path, optional header/footer paths, and format
//
// Returns the formatted documentation string and any rendering error.
func RenderReadme(action any, opts TemplateOptions) (string, error) {
    // Implementation...
}
```

The higher-level entry points are the `Generator` methods in
`internal/generator.go`: `Generator.GenerateFromFile(actionPath string) error`
generates documentation for a single action file, and
`Generator.ProcessBatch(paths []string) error` processes multiple files. Both
ultimately route through `generateByFormat()` to select the output format.

## 🤝 Contributing Guidelines

### Contribution Process

1. **Fork repository** and create feature branch
2. **Make changes** following code style guidelines
3. **Add tests** for new functionality
4. **Update documentation** as needed
5. **Run quality checks** (`mise run test` and `mise run lint`)
6. **Submit pull request** with clear description

### Pull Request Guidelines

- **Clear title** describing the change
- **Detailed description** of what and why
- **Link related issues** if applicable
- **Include tests** for new features
- **Update documentation** for user-facing changes
- **Ensure CI passes** all quality checks

### Code Review Process

- **Two approvals** required for merging
- **All checks must pass** (tests, linting, security)
- **Documentation review** for user-facing changes
- **Performance impact** assessment for core changes

## 🐛 Debugging

### Debug Mode

```bash
# Enable verbose output
gh-action-readme gen --verbose

# Debug configuration
gh-action-readme config show --debug

# Trace execution
TRACE=1 gh-action-readme gen
```

### Common Issues

**Template Errors:**

```bash
# Validate action.yml syntax
gh-action-readme validate --verbose

# Check template syntax
gh-action-readme gen --dry-run --verbose
```

**GitHub API Issues:**

```bash
# Check rate limits
curl -H "Authorization: token $GITHUB_TOKEN" \
  https://api.github.com/rate_limit

# Test API access
gh-action-readme gen --verbose --github-token $GITHUB_TOKEN
```

**Build Issues:**

```bash
# Clean and rebuild
mise run clean
mise run build

# Check dependencies
go mod verify
go mod tidy
```

## 📊 Metrics & Monitoring

### Performance Metrics

- **Generation time** per action
- **GitHub API** request count and timing
- **Memory usage** during processing
- **Cache hit rates** for repeated operations

### Quality Metrics

- **Test coverage** percentage
- **Linting violations** count
- **Security vulnerabilities** detected
- **Documentation coverage** for public APIs

### Tracking Tools

```bash
# Performance benchmarks
go test -bench=. -benchmem ./...

# Memory profiling
go test -memprofile=mem.prof ./...

# Coverage reporting
go test -coverprofile=coverage.out ./...
go tool cover -html=coverage.out
```

---

**Status**: ENTERPRISE READY ✅
*Enhanced gen command, thread-safety, comprehensive testing, and enterprise features fully implemented.*
