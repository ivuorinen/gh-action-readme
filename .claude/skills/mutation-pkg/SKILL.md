---
name: mutation-pkg
description: Run gremlins mutation testing on a specified Go package, following the same pattern as mise run test-mutation
---

The user provides a package path argument (e.g. `./internal/wizard`).

Run the mutation test using the exact `.mise/tasks/test-mutation` pattern, with the gremlins version pinned in
`mise.toml`:

```bash
mise exec -- gremlins unleash --timeout-coefficient 10 --workers 1 <package>
```

Scale `--timeout-coefficient` for larger packages:

- Small packages (≤10 files): 10
- Medium packages (≤25 files): 20 (matches `test-mutation-validation`)
- Large packages (>25 files): 30+

Report:

- Mutation score: killed / total (percentage)
- List surviving mutations: file:line, mutation type (e.g. ConditionalsBoundary, IncrementDecrement)
- Status: ✅ ≥80% (project target) or ❌ below target
- For each surviving mutation, suggest the specific test case or assertion that would kill it
