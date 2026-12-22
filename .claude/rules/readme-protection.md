# README Protection

Never overwrite or modify the repository-root `README.md`, whether through an
Edit/Write tool call or a Bash command (redirection, `cp`, `mv`, `tee`,
`sed -i`, `git checkout`, `git restore`, `mise run readme`, or a
`gh-action-readme gen` / `go run . gen` that writes the root README). The
name match is case-insensitive. Reading it (`cp README.md /tmp/x`) is fine.

Never create a link to a README.md (`ln`, `cp -s`, `cp -l`): a write through
the link writes the README. After a `cd`, give `gen` or `cp -r DIR/.` a
destination other than `.` or `..`, or an absolute one, since the guard does
not follow the `cd`. Call a function without arguments on the line that defines
it, and write them out in its body: a call that gives it any is refused.

For testing generation output, always write to `/tmp/` or `testdata/`.

Enforced by `.claude/hooks/pre-readme-guard.sh` (Edit/Write) and
`.claude/hooks/pre-bash-dangerous-guard.sh` (Bash, which parses the command
with `bash_command_scan.py`).
