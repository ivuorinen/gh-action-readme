---
name: coverage-check
description: Run test coverage check and report per-package breakdown highlighting packages below the 72% gate and 80% new-code target
---

Run the following in the project root:

1. `mise run coverage-check` — compares overall coverage with `COVERAGE_THRESHOLD`, 72.0% when unset.
    - Report the effective threshold, as the task's ✅ or ❌ line names it, and PASS or FAIL against it.
    - When `COVERAGE_THRESHOLD` is set to another value, say so: this result is then not the 72% gate result (step 7).

2. `go test -coverprofile=coverage.out -covermode=atomic ./...` followed by `go tool cover -func=coverage.out`

3. Parse the output and produce a sorted table with two threshold columns:
    - **Gate (72%)**: overall minimum enforced by `mise run coverage-check`
    - **Target (80%)**: goal for all new Go code (`**/*.go`)

    ```text
    | Package           | Coverage | Gate (72%) | Target (80%)        |
    |-------------------|----------|------------|---------------------|
    | ./internal/wizard | 61.2%    | FAIL       | FAIL (gap: 18.8pp)  |
    | ./internal        | 74.1%    | PASS       | FAIL (gap: 5.9pp)   |
    ```

4. Show the overall `total:` line at the bottom.

5. List all packages below 72% (gate failures) with their gap in percentage points.

6. List all packages below 80% (target misses) separately.

7. State clearly the 72% gate result, from the `total:` line: PASS (≥72% overall) or FAIL (<72% overall).
    - Report it separately from step 1's result whenever the effective threshold there is not 72.0%.
