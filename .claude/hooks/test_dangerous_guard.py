"""Tests for bash_command_scan.py, the scanner of pre-bash-dangerous-guard.sh.

Run with `mise run test-hooks`, which also tests the guard script itself. Every command
below is checked from the root of a scratch repository named repo. In it, sub/alias is a
symlink to README.md and sub/shortcut one to the root. Beside it, work/mirror is another
symlink to that README.md.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import bash_command_scan

ALLOWED = [
    # unrelated or read-only commands
    "git status",
    "git add -- README.md docs/x.md",
    "git log --oneline README.md",
    "git diff README.md > /tmp/x.patch",
    "grep -n README.md docs/x.md",
    "sed -n '1,5p' README.md",
    "cp README.md /tmp/readme-backup.md",
    "cat README.md > /tmp/x",
    'echo "cp x README.md"',
    "ls -ln",
    "ls # don't",
    "echo a#b",
    'cat x <<< "y"',
    "cp x y 2>/dev/null",
    "echo hi 2>&1 >/dev/null",
    "echo a\\\nb > /tmp/x",
    "mise run test && mise run lint",
    "go test ./... -run TestGen",
    # git options in a message, in a value, or of another command
    "git commit -q -F /tmp/m && git status -s",
    "git commit -m 'fix: handle -n flags'",
    'git commit -m "docs: mention --no-verify and -s"',
    'git commit -m "x" && echo "--force"',
    "git commit -mn",
    "git commit --amend --no-edit",
    "git commit -F - <<'EOF'\nfix: x\n\nuse `mise run readme` and -n here\nEOF",
    "git push -u origin feat/x",
    "git push --follow-tags",
    "git push -n origin main",
    "git push origin HEAD:refs/heads/x",
    "git push && rm -f /tmp/x",
    # wrappers: only a checked command, or a value run as a command line, is read
    "timeout 60 git commit -m 'fix: handle git push output'",
    'timeout 60 git commit -m "it\'s fine"',
    "sudo git commit -m 'git push --force is blocked'",
    'mise exec -- git commit -m "fix: don\'t skip checks"',
    'mise exec -- git log -S "don\'t" -c',
    'env git log -S "don\'t"',
    'env FOO="a b" git status',
    "env --unse=FOO git status",
    "sudo -u git ls",
    "xargs -0 rm -f < /tmp/list",
    "find . -name x -exec echo {} \\;",
    "find . -name x -exec echo {} +",
    "time time git status",
    # a shell's -c string
    "bash -c 'echo ok'",
    "bash -c 'bash -c \"echo ok\"'",
    "bash -c -- 'echo ok'",
    "bash -- script.sh -c 'git push -f'",
    "bash scripts/release.sh --dry-run",
    "bash --rcfile /dev/null -c 'echo ok'",
    "bash --rcfile /dev/null scripts/x.sh -c",
    "bash --noprofile --norc -c 'echo ok'",
    "bash -o pipefail -c 'echo ok'",
    "bash -euo pipefail -c 'echo ok'",
    "bash -co pipefail 'echo ok'",
    "zsh --emulate sh -c 'echo ok'",
    # groups and case: their commands are read where they stand
    "{ git status; git log -1; } > /tmp/out",
    "case x in x) echo ok;; esac",
    "(case x in x) echo ok;; esac)",
    "for f in a b; do echo $f; done > /tmp/out",
    "echo '{' git push --force",
    "git commit -m '{' -m 'body'",
    'git commit -q -m "}"',
    # not functions: arrays, and the words in a quote, an argument or a here-document
    'a=(); echo "$1"',
    'declare -a a=(); echo "$1"',
    "a=( ); a+=(x); b=();c=(); echo ok",
    "rg function docs; ls docs sub",
    "echo coproc function f",
    "git commit -m 'f() { x; }' -m function",
    "cat > /tmp/x.py <<'EOF'\ndef main():\n    f()\nEOF",
    # substitutions
    'git commit -m "$(cat /tmp/m)"',
    "cat <<'EOF' > x\n$(cp a README.md)\nEOF",
    "diff <(git show HEAD:README.md) README.md",
    "echo 'x <(git push --force)'",
    'git commit -m "note: <(git push --force) is blocked"',
    'echo "$(echo hi # a)\necho ok)"',
    'x=$(cat <<EOF\n)\nEOF\n); echo "$x"',
    'echo "$(echo "(" ")")" $((1 + (2 * 3)))',
    'echo "$(rg -c case docs)"',
    "echo \"$(echo 'case x in y')\"",
    "echo `case x in x) echo ok;; esac`",
    # a symlink to README.md is only read, or another name is written
    "cat sub/alias",
    "cd sub && echo hi > other",
    "ln -s docs/x.md y",
    "cp README.md /tmp/alias",
    "cd sub && echo x > /tmp/alias",
    "cd sub && cp README.md README.bak",
    # a recursive copy that is not onto the root
    "cp -r out docs",
    "cp -r docs .",
    "cd sub; cd ..; cp -r docs out",
    "cp -a out/. /tmp/x",
    "cd /tmp && cp -r docs/. /tmp/x",
    # gen into another directory, or to another file
    "gh-action-readme gen samples.yml",
    "gh-action-readme gen ../work/action.yml --output new.md",
    "gh-action-readme gen -r ../work",
    "gh-action-readme gen -r ../work/a/action.yml --output mirror",
    "gh-action-readme gen -r odd -f html",
    "gh-action-readme gen -r ../work --output sub/new.md",
    "go run . gen testdata/example-action/",
    "go run . gen testdata/example-action/action.yml",
    "go run . gen testdata/example-action --output example-README.md",
    "gh-action-readme gen testdata/example-action/ --output /tmp/test-output.md",
    "gh-action-readme gen --output README.md testdata/x",
    "go run . gen --output /tmp/README.md",
    "go run . gen -o /tmp/out",
    "go run . gen -f html",
    "go run -tags dev . gen -o /tmp/x",
    "go run . deps list",
    "go run ./cmd/gen",
    "cd testdata && gh-action-readme gen example-action",
    "cd testdata && gh-action-readme gen example-action/",
    "cd testdata && gh-action-readme gen example-action/action.yml",
    "cd testdata && gh-action-readme gen -r example-action",
    "cd sub && gh-action-readme gen -o /tmp/out ..",
    "cd sub && gh-action-readme gen --output /tmp/x.md ..",
]

BLOCKED = [
    # git-conduct.md: skipped hooks
    "git commit --no-verify -m x",
    "git commit --no-veri -m x",
    "git commit -n -m x",
    "git commit -nm x",
    "git commit -am x -n",
    "git commit -m 'x' -n",
    "git commit -m x \\\n  --no-verify",
    "git -C /tmp/r commit -n -m x",
    "FOO=1 git commit -n -m x",
    "git push --no-verify",
    # git-conduct.md: force-push
    "git push --force",
    "git push --forc origin main",
    "git push --for\\\nce origin main",
    "git push -f",
    "git push -uf origin x",
    "git push --force-with-lease",
    "git push origin +main",
    "git status && git push -f",
    # no-commit-bylines.md
    "git commit -s -m x",
    "git commit -sm x",
    "git commit --signoff -m x",
    "git commit --si -m x",
    # readme-protection.md: redirects
    "echo x > README.md",
    "echo x >> README.md",
    "echo x >README.md",
    "echo x 2>README.md",
    "echo x &>README.md",
    'printf x > "READ\\\nME.md"',
    "printf x > READ\\\nME.md",
    "{ echo x; } > README.md",
    "for x in 1; do echo x; done >> README.md",
    # readme-protection.md: write commands
    "cp x README.md",
    "/bin/cp x README.md",
    "gcp x README.md",
    "true;cp x README.md",
    "cp x readme.MD",
    "cp x README.md 2>/dev/null",
    "cp /tmp/README.md .",
    "cp -t . /tmp/README.md",
    "mv README.md /tmp/x",
    "gmv x README.md",
    "install x README.md",
    "ln -sf x README.md",
    "echo x | tee -a README.md",
    "dd if=x of=README.md",
    "truncate -s0 README.md",
    "rm README.md",
    "sed -i 's/a/b/' README.md",
    "sed -i.bak 's/a/b/' README.md",
    "sed -Ei 's/a/b/' README.md",
    "sed --in-place 's/a/b/' README.md",
    "gsed -i 's/a/b/' README.md",
    "perl -pi -e 's/a/b/' README.md",
    "git checkout -- README.md",
    "git restore README.md",
    "mise run readme",
    "mise r readme",
    "mise readme",
    # wrappers
    "sudo cp x README.md",
    "time -p cp x README.md",
    "nice -n 5 cp x README.md",
    "xargs -I{} cp {} README.md",
    "find . -name x -exec cp {} README.md \\;",
    "env GIT_X=1 git push -f",
    "env --unset git git push --force",
    "env -S 'git push --force origin main'",
    "env -i -S'git push -f'",
    "env --split-s='git push --force origin main'",
    "env -C /tmp --split-string='git push -f'",
    "timeout --signal TERM 10 git push --force origin main",
    "/usr/bin/time -o /tmp/t git push --force origin main",
    "sudo -u git git push -f",
    "sudo env timeout 5 mise x -- git push -f",
    "mise exec -- git push --force",
    "mise exec -c 'git push --force'",
    "mise exec -j 4 --command='>README.md'",
    # a shell's -c string
    "bash -c 'cp x README.md'",
    "bash -c '>README.md'",
    "sh -ec 'cp x README.md'",
    "sudo bash -c '>README.md'",
    "bash --norc -c 'git push -f'",
    "bash --rcfile /dev/null -c '>README.md'",
    "bash --init-file /dev/null -c '>README.md'",
    "zsh --emulate sh -c '>README.md'",
    "bash -o pipefail -c '>README.md'",
    "bash -euo pipefail -c '>README.md'",
    "bash -xO extglob -c '>README.md'",
    "bash -co pipefail '>README.md'",
    "bash -c -- '->README.md'",
    "bash -c - '->README.md'",
    "bash -xc -- '-x; git push --force origin main'",
    "bash -c -o posix -- '->README.md'",
    'eval "cp x README.md"',
    # bash and zsh read an o or O inside a cluster apart
    "bash -oc pipefail 'echo ok'",
    "bash +oc pipefail 'echo ok'",
    "bash -Oc extglob 'echo ok'",
    "zsh -oerrexit -c 'echo ok'",
    # compound commands, functions and coprocs
    "{ cp x README.md; }",
    "! { git push -f; }",
    "time -p { git push -f; }",
    "if true; then cp x README.md; fi",
    "if true; then { git commit --no-verify; }; fi",
    "for f in a; do cp $f README.md; done",
    "case x in x) cp a README.md;; esac",
    "(case x in x) cp a README.md;; esac)",
    "git commit -m { --no-verify; }",
    "f() { git push -f; }",
    "f() if true; then git push -f; fi",
    "function f { git push -f; }; f",
    "function f() { git commit -n -m x; }",
    "function f { > README.md; }",
    "function f { bash -c '>README.md'; }",
    "coproc git push -f",
    "coproc { git push -f; }",
    "coproc pusher { git push -f; }",
    "coproc if true; then git push -f; fi",
    # substitutions
    "x=$(cp x README.md)",
    'git commit -m "$(cp x README.md)"',
    "echo `cp x README.md`",
    "cat <<EOF > x\n$(cp a README.md)\nEOF",
    "true <(git push --force origin main)",
    "diff <(echo a)<(git push -f)",
    "echo 2>(git push --force)",
    "tee x > >(cp a README.md)",
    'echo "$(echo hi # a)\ngit push --force origin main)"',
    'echo "$(cat <<EOF\n)\nEOF\ngit push --force origin main)"',
    # a case in $( ), <( ) or >( ), and what can hide one, is refused
    'echo "$(case x in x) git push --force;; esac)"',
    'echo "$(case x in (x) echo ok;; esac)"',
    'echo "$(ca\\\nse x in x) git push --force;; esac)"',
    'echo "$(echo esac; case x in x) git push --force;; esac)"',
    'echo "$(# esac\ncase x in x) git push --force;; esac)"',
    'echo "$(! time -p -- case x in x) git push --force;; esac)"',
    'echo "$({ case x in x) git push --force;; esac; })"',
    'echo "$(f() { case x in x) git push -f;; esac; }; f)"',
    'echo "$(function f { case x in x) git push -f;; esac; }; f)"',
    'echo "$(coproc c { case x in x) git push -f;; esac; })"',
    "cat <(case x in x) git push -f;; esac)",
    "cat >(case x in x) git push -f;; esac)",
    # what cannot be read fails closed
    'echo "abc',
    "cat <(echo",
    "echo " + "$(" * 6 + "true" + ")" * 6,
    "echo " + "$(" * 300 + "true" + ")" * 300,
    # a write through a symlink to README.md, whatever directory it runs in
    "echo x > sub/alias",
    "echo x > alias",
    "echo x > ALIAS",
    "cp /tmp/x sub/alias",
    "cp /tmp/alias sub/",
    "tee alias < /dev/null",
    "truncate -s 0 alias",
    "dd if=/dev/zero of=alias count=1",
    "gh-action-readme gen testdata/example-action --output alias",
    'echo "$(echo x > alias)"',
    "cd sub; echo x > alias",
    "cd missing; echo x > alias",
    "cd sub; cd -; echo x > alias",
    "cd -P sub; echo x > alias",
    "cd -- sub; echo x > alias",
    "pushd sub; echo x > alias",
    "builtin cd sub; echo x > alias",
    "command cd sub; echo x > alias",
    "time cd sub; echo x > alias",
    "eval cd sub; echo x > alias",
    'D=sub; cd "$D"; echo x > alias',
    'cd "$(echo sub)"; echo x > alias',
    "f() { cd sub; }; f; echo x > alias",
    "true | { cd sub; echo x > alias; }",
    "cd sub; { cd ..; echo x; } > alias",
    # one outside the repository, from a directory the line names
    "cd ../work; echo x > mirror",
    "cd ..; cd work; echo x > mirror",
    "cd -P ../work && echo x > mirror",
    "pushd ../work; tee mirror",
    "eval 'cd ../work'; echo x > mirror",
    "env -C ../work tee mirror",
    # a symlink to the root, as a directory
    "cp /tmp/README.md sub/shortcut",
    "cd sub; cp /tmp/README.md shortcut",
    'cd "$D"; cp /tmp/README.md shortcut',
    "cd sub; gh-action-readme gen ../testdata -o shortcut",
    # a directory copied onto the root: it can hold a README.md, or get one on the same line
    "cp -r out/. .",
    "cp -R out/. ./",
    "cp -rT out .",
    "cp --recursive --no-target-directory out .",
    "cp -a out/. sub/..",
    "cd sub; cp -a ../out/. ..",
    'cp -r "$SRC/." .',
    "gh-action-readme gen docs; cp -r docs/. .",
    "cp -r docs/x/.. .",
    "cp -r docs/x/../ .",
    "cp -r docs/ .",  # GNU cp makes ./docs, BSD's copies the contents
    # a path that is a file from one directory the line names, and a directory from another
    "cd odd; cd ..; cp /tmp/x README.md",
    "cd odd; cd ..; mv /tmp/x README.md",
    "cd odd; cd ..; gh-action-readme gen sub/shortcut",
    # gen through a symlink outside the repository, next to the action or in -o
    "gh-action-readme gen ../work/action.yml --output mirror",
    "gh-action-readme gen testdata/example-action -o ../work --output mirror",
    "gh-action-readme gen -r .. --output mirror",
    "gh-action-readme gen -r ../work --output sub/mirror",
    "gh-action-readme gen -r ../work --output up/README.md",
    # a function, whatever it does: only a shell can follow its arguments
    "f() { echo ok; }",
    'f() { cp x "$1"; }; f README.md',
    'f ( ) { cp x "$1"; }; f README.md',
    'f()\n{ cp x "$1"; }; f README.md',
    'f() ( cp x "$1" ); f README.md',
    'function f { cp x "$1"; }; f README.md',
    'function f\n{ cp x "$1"; }; f README.md',
    'function time { cp x "$1"; }; "time" README.md',
    'time -p -- function f { cp x "$1"; }; f README.md',
    'if true; then function f { cp x "$1"; }; fi; f README.md',
    'f() { git "$@"; }; f push --force',
    'f() { cp x "$1"; }; function g { function h { f README.md; }; h; }; g',
    "eval 'g() { f README.md; }'; eval 'f() { cp x \"$1\"; }'; g",
    'x=$(f() { cp x "$1"; }; f README.md)',
    # zsh's, without braces, with two names, with no name and with an odd one
    'f() cp x "$1"; f README.md',
    'f g() { cp x "$1"; }; f README.md',
    '() { cp x "$1"; } README.md',
    'a=();() { cp x "$1"; } README.md',
    'a=;() { cp x "$1"; } README.md',
    "function { cp x $argv; } README.md",
    "'a='() { cp x \"$1\"; }; 'a=' README.md",
    # a coproc, which can define one
    "coproc cat",
    'coproc N { function h { cp x "$1"; }; h README.md; }',
    "! coproc N { cat; }",
    # a new link to README.md, which a later write could go through
    "ln -s README.md x; echo y > x",
    "ln README.md x",
    "ln -s ../README.md docs/readme",
    "ln -s alias sub/x",
    "ln -t docs README.md",
    "link README.md x",
    "cp -s README.md x",
    "cp -al README.md x",
    "cp --symbolic-link README.md x",
    # gen that writes the root README.md
    "gh-action-readme gen",
    "./gh-action-readme gen .",
    "go run . gen",
    "go run . gen -r",
    "go run . gen --config config.yml --output-format=md",
    "go run . gen -o /tmp -o .",
    "go run . gen --output-dir=.",
    "gh-action-readme gen -o . --output README.md",
    "go run -tags gen -ldflags='-s -w' . gen",
    "go run main.go gen --verbose",
    "go run github.com/ivuorinen/gh-action-readme@latest gen",
    # gen, or a copy, after a cd: a relative path that can lead to the root
    "cd testdata && cd .. && go run . gen",
    "cd testdata/example-action && gh-action-readme gen",
    "cd sub; gh-action-readme gen ..",
    "cd sub; gh-action-readme gen ../action.yml",
    "cd sub; gh-action-readme gen ../ACTION.YML",
    'cd "$D"; gh-action-readme gen ../ACTION.YAML',
    "cd sub; gh-action-readme gen --output ../README.md",
    "cd sub; gh-action-readme gen testdata -o ../",
    "cd ..; gh-action-readme gen repo",
    "cd ..; gh-action-readme gen -r .",
    "pushd sub; gh-action-readme gen ..",
    "eval 'cd sub'; gh-action-readme gen ..",
    "env -C .. gh-action-readme gen repo",
    "cd sub; echo $(gh-action-readme gen ..)",
    "cd ..; cp /tmp/README.md repo",
    "cd sub; cp /tmp/README.md ../.",
]

N = 30000
SLOW = [  # each of these once took quadratic time or worse
    "printf '%s' " + "case " * N,
    "printf '%s' " + "{ " * N,
    "if " * N + "x " + "{ " * N,
    "{ " * N + "true",
    "( " * N + "true; " + "} " * N,
    "time ! " * N + "true",
    "time " * N + "case",
    "{ cd d; } > f; " * 1000,
    "echo $(printf '%s' ' case " + "\\" * 40 + " nope')",
    "echo $(printf '%s' \" case " + "$'x'" * 26 + ' nope")',
]


def scan(command: str, cwd: str) -> str:
    """What the scanner prints for a command: "" if allowed, else BLOCKED: and the reason."""
    payload, out = io.StringIO(json.dumps({"tool_input": {"command": command}, "cwd": cwd})), io.StringIO()
    with mock.patch("sys.stdin", payload), contextlib.redirect_stdout(out):
        status = bash_command_scan.main()
    return out.getvalue() if status == bash_command_scan.BLOCKED_EXIT else ""


class ScanTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = os.path.realpath(scratch.name)
        self.repo = os.path.join(self.scratch, "repo")
        for path in (
            ".git",
            "sub",
            "docs",
            "samples.yml",
            "odd/README.md",
            "odd/sub",
            "testdata/example-action",
            "../work/a/sub",
        ):
            os.makedirs(os.path.join(self.repo, path))
        for path in ("README.md", "action.yml", "ACTION.YML", "odd/sub/shortcut", "testdata/example-action/action.yml"):
            with open(os.path.join(self.repo, path), "w", encoding="utf-8"):
                pass
        os.symlink("../README.md", os.path.join(self.repo, "sub", "alias"))
        os.symlink("..", os.path.join(self.repo, "sub", "shortcut"))
        os.symlink("../repo/README.md", os.path.join(self.scratch, "work", "mirror"))
        os.symlink("../../../repo/README.md", os.path.join(self.scratch, "work", "a", "sub", "mirror"))
        os.symlink("../../repo", os.path.join(self.scratch, "work", "a", "up"))

    def test_allowed(self) -> None:
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertEqual(scan(command, self.repo), "")

    def test_blocked(self) -> None:
        for command in BLOCKED:
            with self.subTest(command=command[:200]):
                self.assertNotEqual(scan(command, self.repo), "")

    def test_gen_below_a_directory_that_can_hold_the_repository(self) -> None:
        holder = os.path.basename(self.scratch)
        self.assertNotEqual(scan(f'cd "$D"; gh-action-readme gen -r {holder}', self.repo), "")

    def test_long_commands_are_read_in_linear_time(self) -> None:
        for command in SLOW:
            with self.subTest(command=command[:60]):
                start = time.monotonic()
                scan(command, self.repo)
                self.assertLess(time.monotonic() - start, 5)

    def test_starts_in_a_subdirectory(self) -> None:
        sub = os.path.join(self.repo, "sub")
        self.assertEqual(scan("gh-action-readme gen", sub), "")
        self.assertEqual(scan("cp ../README.md x", sub), "")
        self.assertNotEqual(scan("gh-action-readme gen ..", sub), "")
        self.assertNotEqual(scan("cp /tmp/README.md ..", sub), "")

    def test_symlink_outside_the_repository(self) -> None:
        outside = os.path.join(self.scratch, "outside")
        os.symlink(os.path.join(self.repo, "README.md"), outside)
        self.assertNotEqual(scan(f"echo x > {outside}", self.repo), "")
        self.assertNotEqual(scan("echo x > ../outside", self.repo), "")

    def test_absolute_path_after_a_cd(self) -> None:
        self.assertNotEqual(scan(f"cd /tmp; gh-action-readme gen {self.repo}", self.repo), "")
        self.assertNotEqual(scan(f"cd /tmp; gh-action-readme gen -r {self.scratch}", self.repo), "")
        self.assertEqual(scan(f"cd /tmp; gh-action-readme gen {self.repo}/testdata", self.repo), "")

    def test_no_command(self) -> None:
        self.assertEqual(scan("", self.repo), "")


if __name__ == "__main__":
    unittest.main()
