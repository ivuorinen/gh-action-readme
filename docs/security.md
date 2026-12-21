# Security Policy

## Supported Versions

We provide security updates for the following versions of gh-action-readme:

| Version  | Supported          |
|----------|--------------------|
| latest   | :white_check_mark: |
| < latest | :x:                |

## Reporting a Vulnerability

We take security vulnerabilities seriously. If you discover a security issue in gh-action-readme, please report it responsibly.

### How to Report

1. **Do NOT create a public GitHub issue** for security vulnerabilities
2. Send an email to [security@ivuorinen.dev](mailto:security@ivuorinen.dev) with:

- Description of the vulnerability
- Steps to reproduce the issue
- Potential impact assessment
- Any suggested fixes (if available)

### What to Expect

- **Acknowledgment**: We'll acknowledge receipt of your report within 48 hours
- **Investigation**: We'll investigate and validate the report within 5 business days
- **Resolution**: We'll work on a fix and coordinate disclosure timeline
- **Credit**: We'll credit you in the security advisory (unless you prefer to remain anonymous)

## Security Measures

### Automated Security Scanning

We employ multiple layers of automated security scanning:

- **osv-scanner**: Dependency vulnerability scanning against the OSV database, and the license allowlist check
- **gosec**: Go source security analysis
- **Trivy**: Container and filesystem security scanning
- **gitleaks**: Secrets detection and prevention
- **CodeQL**: Static code analysis
- **Renovate**: Automated dependency updates, including every tool pinned in `mise.toml`

### Secure Development Practices

- All dependencies are regularly updated
- Security patches are prioritized
- Code is reviewed by maintainers
- CI/CD pipelines include security checks
- Container images are scanned for vulnerabilities

### Supply Chain Security

- Dependencies are pinned to specific versions
- SBOM (Software Bill of Materials) is generated for releases
- Artifacts are signed using Cosign
- Docker images are built with minimal attack surface

## Security Configuration

### For Users

When using gh-action-readme in your projects:

1. **Keep Updated**: Always use the latest version
2. **Review Permissions**: Only grant necessary GitHub token permissions
3. **Validate Inputs**: Sanitize any user-provided inputs
4. **Monitor Dependencies**: Use Dependabot or similar tools

### For Contributors

When contributing to gh-action-readme:

1. **Follow Security Guidelines**: See [CONTRIBUTING.md](../CONTRIBUTING.md)
2. **Run Security Scans**: Use `mise run security` before submitting PRs
3. **Handle Secrets Carefully**: Never commit secrets or API keys
4. **Update Dependencies**: Keep dependencies current and secure

## Known Security Considerations

### GitHub Token Usage

gh-action-readme requires GitHub API access for dependency analysis:

- Uses read-only operations when possible
- Respects rate limits to prevent abuse
- Caches results to minimize API calls
- Never stores or logs authentication tokens

### Template Processing

Template rendering includes security measures:

- No execution of arbitrary code
- Limited template functions to prevent injection

#### HTML output escaping

The `html` output format renders through Go's `html/template`, which
auto-escapes all interpolated action fields (name, description, inputs,
outputs). Values such as `<`, `>`, and `&` in action metadata are emitted as
`&lt;`, `&gt;`, and `&amp;`, so HTML generated from untrusted `action.yml` files
is XSS-safe with respect to the action's own fields.

One nuance: the configured header/footer files are written to the output
verbatim (not escaped). These are operator-controlled configuration, not
untrusted action metadata, so only use header/footer content you trust.

## Security Tools and Commands

### Local Security Testing

```bash
# Run all security scans
mise run security

# Individual scans
mise run vuln      # Go dependency vulnerability check (osv-scanner)
mise run gosec     # Go source scan
mise run trivy     # Filesystem scanning (fails on HIGH or CRITICAL)
mise run gitleaks  # Secrets detection (secrets redacted in the output)

# Dependency license check (also fails on known vulnerabilities)
mise run licenses
```

### CI/CD Security

Our GitHub Actions workflows automatically run:

- Security scans on every PR and push
- Weekly scheduled vulnerability checks
- Dependency reviews for pull requests
- Container image security scanning

## Security Best Practices for Users

### GitHub Actions Usage

```yaml
# Recommended secure usage
- name: Generate README
  uses: ivuorinen/gh-action-readme@v1
  with:
    github-token: ${{ secrets.GITHUB_TOKEN }}
    # Limit token permissions in workflow
  permissions:
    contents: read
    metadata: read
```

### Local Development

```bash
# Install the security tools (osv-scanner, gosec, trivy, gitleaks) at their pinned versions
mise install

# Run before committing
mise run security
```

## Incident Response

In case of a security incident:

1. **Immediate Response**: Assess and contain the issue
2. **Communication**: Notify affected users through security advisories
3. **Remediation**: Release patches and updated documentation
4. **Post-Incident**: Review and improve security measures

## Security Contact

For security-related questions or concerns:

- **Email**: [security@ivuorinen.dev](mailto:security@ivuorinen.dev)
- **PGP Key**: Available upon request
- **Response Time**: Within 48 hours for security issues

---

*This security policy is reviewed quarterly and updated as needed to reflect current best practices and threat landscape.*
