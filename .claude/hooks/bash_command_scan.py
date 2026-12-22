#!/usr/bin/env python3
"""Check a Bash tool call for prohibited git options and README.md writes.

Called by pre-bash-dangerous-guard.sh with the Claude Code hook payload (JSON)
on stdin. The command is split into simple commands, each with its own argv
(bash_lexer.py, beside this script), so an option is judged by the command it
belongs to: a `-n` inside a commit
message, or the `-f` of an `rm` later in a chain, is not a git option. Quotes,
comments, line continuations and here-documents are understood; the text of a
command substitution ($(...) or backticks) outside single quotes, of a process
substitution (<(...) or >(...)) outside quotes, and of an unquoted
here-document, is checked as a command of its own, since the shell runs it.
A function definition or a coproc is refused: its commands run elsewhere than
where they are written (see runs_elsewhere).

Enforces:
    git-conduct.md: no --no-verify or `git commit -n`, no force-push.
    no-commit-bylines.md: no `git commit -s` or --signoff.
    readme-protection.md: no write to README.md, whether a redirect, the
    destination of a write command, `mise run readme`, or a
    `gh-action-readme gen` that writes the repository-root README.md.

Exit status: 0 allowed; 3 blocked, with "BLOCKED: <reason>" on stdout. Any
other status is a failure, which the guard also turns into a block.
"""

from __future__ import annotations

import bisect
import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import NamedTuple

from bash_lexer import RESERVED, Command, Lexer, after_time, simple_commands

BLOCKED_EXIT = 3
MAX_DEPTH = 5
TOO_DEEP = f"commands nested more than {MAX_DEPTH} deep"
DEFERRED = "a function definition or coproc is not read; run its commands directly"

NO_VERIFY = "--no-verify skips required git hooks (git-conduct.md). Fix the underlying hook failure instead."
COMMIT_N = "git commit -n skips required git hooks (git-conduct.md). Fix the underlying hook failure instead."
FORCE_PUSH = "force-push is prohibited (git-conduct.md). Use a new branch or a revert commit."
SIGNOFF = "-s/--signoff generates a Signed-off-by trailer (no-commit-bylines.md). Remove it."
README = "README.md is protected (readme-protection.md). Do not write it from Bash; use /tmp/ or testdata/."

ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


# --- context ------------------------------------------------------------------


@dataclass
class Context:
    cwd: str
    root: str | None

    def resolve(self, path: str) -> str:
        return os.path.realpath(os.path.join(self.cwd, os.path.expanduser(path)))

    def is_dir(self, path: str) -> bool:
        return path.endswith("/") or path in (".", "..") or os.path.isdir(self.resolve(path))

    def chdir(self, path: str) -> None:
        if path != "-":
            self.cwd = self.resolve(path)

    def writes_readme(self, path: str) -> bool:
        """Whether writing path writes a README.md: cp, tee and > follow a symlink to one.
        rm, mv and ln replace the link instead, so for them this errs toward blocking."""
        return is_readme(path) or is_readme(self.resolve(path))

    def is_root_readme(self, path: str) -> bool:
        resolved = self.resolve(path)
        return self.root is not None and is_readme(resolved) and os.path.dirname(resolved) == self.root

    def holds_root(self, directory: str) -> bool:
        """Whether the repository root is directory or inside it."""
        if self.root is None:
            return False
        resolved = self.resolve(directory)
        return self.root == resolved or self.root.startswith(resolved.rstrip("/") + "/")


def is_readme(path: str) -> bool:
    return os.path.basename(path.rstrip("/")).lower() == "readme.md"


def repo_root(cwd: str) -> str | None:
    """The nearest directory holding .git (a worktree's is a file), else CLAUDE_PROJECT_DIR."""
    path = os.path.realpath(cwd)
    while not os.path.exists(os.path.join(path, ".git")):
        if os.path.dirname(path) == path:
            root = os.environ.get("CLAUDE_PROJECT_DIR", "")
            return os.path.realpath(root) if root else None
        path = os.path.dirname(path)
    return path


# --- argv normalisation ---------------------------------------------------------

# Commands that run a command taken from their arguments; see check_wrapped.
WRAPPERS = frozenset("time command builtin exec nohup env sudo doas nice timeout stdbuf xargs".split())
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
GNU_PREFIXED = frozenset({"cp", "mv", "ln", "install", "tee", "truncate", "rm", "unlink", "shred", "dd", "sed"})


def command_name(word: str) -> str:
    name = os.path.basename(word.lstrip("\\"))
    return name[1:] if name.startswith("g") and name[1:] in GNU_PREFIXED else name


def unwrap_index(words: list[str], i: int = 0) -> int:
    """The index after the assignments and reserved words that start at i."""
    while i < len(words) and (ASSIGNMENT.match(words[i]) or words[i] in RESERVED):
        i += 1
    return i


def name_index(words: list[str]) -> int:
    """Where a command's name is: after its assignments, reserved words and `time` prefixes,
    so the `coproc` of `time ! coproc cd sub` is seen as one of the words before it."""
    i = unwrap_index(words)
    while words[i : i + 1] == ["time"]:
        i = unwrap_index(words, after_time(words, i))
    return i


def wrapped(name: str, args: list[str]) -> list[str] | None:
    """The arguments a wrapper or `mise exec` takes its command from; None for any other command."""
    if name == "mise" and args[:1] in (["exec"], ["x"]):
        return args[1:]
    return args if name in WRAPPERS else None


# --- option parsing -------------------------------------------------------------


@dataclass(frozen=True)
class Spec:
    """How one command's options read: which letters set a flag or take a value."""

    short_flags: dict[str, str] = field(default_factory=dict)
    short_values: str = ""  # letters whose value is attached or the next word
    short_attached: str = ""  # letters whose optional value can only be attached
    long_values: frozenset[str] = frozenset()
    long_flags: tuple[tuple[str, str, int], ...] = ()  # (full name, flag, shortest prefix)


def longs(names: str) -> frozenset[str]:
    """The long options named, space-separated and without their leading --."""
    return frozenset("--" + name for name in names.split())


def parse_args(args: list[str], spec: Spec) -> tuple[set[str], list[str], dict[str, str]]:
    """Returns (flags set, positional operands, {option: value})."""
    flags: set[str] = set()
    operands: list[str] = []
    values: dict[str, str] = {}
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--":
            operands += args[i:]
            break
        if arg.startswith("--"):
            i += parse_long(arg, args[i:], spec, flags, values)
        elif arg.startswith("-") and arg != "-":
            i += parse_short(arg, args[i:], spec, flags, values)
        else:
            operands.append(arg)
    return flags, operands, values


def leading_options(args: list[str], spec: Spec) -> dict[str, str]:
    """{option: value} for the options before the first operand, where getopt stops
    reading options: the later ones belong to the command being run."""
    values: dict[str, str] = {}
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "--":
        parse = parse_long if args[i].startswith("--") else parse_short
        i += 1 + parse(args[i], args[i + 1 :], spec, set(), values)
    return values


def long_name(name: str, names: frozenset[str]) -> str:
    """The option getopt_long reads name as: itself, or the one option it uniquely
    abbreviates (--split-s is --split-string). A tool that takes no abbreviation,
    such as mise, rejects one anyway."""
    matches = [full for full in names if full.startswith(name)]
    return matches[0] if name not in names and len(matches) == 1 else name


def parse_long(arg: str, rest: list[str], spec: Spec, flags: set[str], values: dict[str, str]) -> int:
    name, has_value, value = arg.partition("=")
    for full, flag, shortest in spec.long_flags:
        if len(name) >= shortest and full.startswith(name):
            flags.add(flag)
    name = long_name(name, spec.long_values)
    if has_value:
        values[name] = value
        return 0
    if name in spec.long_values and rest:
        values[name] = rest[0]
        return 1
    return 0


def parse_short(arg: str, rest: list[str], spec: Spec, flags: set[str], values: dict[str, str]) -> int:
    for idx, letter in enumerate(arg[1:], start=2):
        if letter in spec.short_flags:
            flags.add(spec.short_flags[letter])
        elif letter in spec.short_values:
            attached = arg[idx:]
            values["-" + letter] = attached or (rest[0] if rest else "")
            return 0 if attached or not rest else 1
        elif letter in spec.short_attached:
            values["-" + letter] = arg[idx:]
            return 0
    return 0


# --- git --------------------------------------------------------------------------

GIT_GLOBAL_VALUES = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"})
NO_VERIFY_FLAG = ("--no-verify", "no-verify", len("--no-ver"))
COMMIT = Spec(
    short_flags={"n": "n", "s": "signoff"},
    short_values="mFCct",
    short_attached="Su",
    long_values=longs("message file author date template reuse-message reedit-message fixup squash cleanup trailer")
    | longs("pathspec-from-file"),
    long_flags=(NO_VERIFY_FLAG, ("--signoff", "signoff", len("--si"))),
)
FORCE_FLAGS = tuple((name, "force", len("--for")) for name in ("--force", "--force-with-lease", "--force-if-includes"))
PUSH = Spec(
    short_flags={"f": "force"},
    short_values="o",
    long_values=longs("repo receive-pack exec push-option"),
    long_flags=(NO_VERIFY_FLAG, *FORCE_FLAGS),
)
GIT_README_WRITERS = frozenset({"checkout", "restore", "rm", "mv"})


def git_subcommand(args: list[str]) -> tuple[str | None, list[str]]:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_GLOBAL_VALUES else 1
    return (args[i], args[i + 1 :]) if i < len(args) else (None, [])


def check_git(args: list[str]) -> str | None:
    sub, rest = git_subcommand(args)
    if sub == "commit":
        return check_commit(rest)
    if sub == "push":
        return check_push(rest)
    return README if sub in GIT_README_WRITERS and any(map(is_readme, parse_args(rest, Spec())[1])) else None


def check_commit(args: list[str]) -> str | None:
    flags = parse_args(args, COMMIT)[0]
    reasons = {"no-verify": NO_VERIFY, "n": COMMIT_N, "signoff": SIGNOFF}
    return next((reason for flag, reason in reasons.items() if flag in flags), None)


def check_push(args: list[str]) -> str | None:
    flags, operands, _ = parse_args(args, PUSH)
    if "no-verify" in flags:
        return NO_VERIFY
    return FORCE_PUSH if "force" in flags or any(op.startswith("+") for op in operands) else None


# --- commands that write files ----------------------------------------------------

COPY = Spec(short_values="St", long_values=longs("suffix target-directory"))
INSTALL = Spec(short_values="gmoSt", long_values=longs("group mode owner suffix target-directory strip-program"))
COPY_SPECS = {"cp": COPY, "mv": COPY, "ln": COPY, "install": INSTALL}
# Every operand of these is written or removed.
OPERAND_WRITERS = {"tee": Spec(), "rm": Spec(), "unlink": Spec()}
OPERAND_WRITERS |= {"truncate": Spec(short_values="sr", long_values=longs("size reference"))}
OPERAND_WRITERS |= {"shred": Spec(short_values="ns", long_values=longs("iterations size"))}
# -i takes the rest of its word as a backup suffix (-i.bak), so it ends a cluster.
SED = Spec(
    short_values="efl",
    short_attached="i",
    long_values=longs("expression file line-length"),
    long_flags=(("--in-place", "in-place", len("--in")),),
)
PERL = Spec(short_values="eEIMm", short_attached="i0l")


def copy_targets(name: str, args: list[str], ctx: Context) -> list[str]:
    """The paths a cp/mv/ln/install command writes (and, for mv, removes)."""
    _, operands, values = parse_args(args, COPY_SPECS[name])
    target = values.get("-t", values.get("--target-directory"))
    if target is not None:
        written = [os.path.join(target, os.path.basename(op)) for op in operands]
    elif len(operands) >= 2:
        *sources, dest = operands
        written = [os.path.join(dest, os.path.basename(s)) for s in sources] if ctx.is_dir(dest) else [dest]
    else:
        written = [os.path.basename(op) for op in operands] if name == "ln" else []
    return written + (operands if name == "mv" else [])


def check_sed(args: list[str]) -> str | None:
    flags, operands, values = parse_args(args, SED)
    in_place = "in-place" in flags or "-i" in values
    files = operands if values.keys() & {"-e", "-f", "--expression", "--file"} else operands[1:]
    return README if in_place and any(map(is_readme, files)) else None


def check_perl(args: list[str]) -> str | None:
    _, operands, values = parse_args(args, PERL)
    files = operands if values.keys() & {"-e", "-E"} else operands[1:]
    return README if "-i" in values and any(map(is_readme, files)) else None


# --- mise and the generator ---------------------------------------------------------

MISE_GLOBAL = Spec(short_values="CEj", long_values=longs("cd env jobs"))
GEN = Spec(
    short_flags={"r": "--recursive", "v": "", "q": ""},
    short_values="fot",
    long_values=longs("output-format output-dir output theme ignore-dirs config"),
    long_flags=(("--recursive", "--recursive", len("--recursive")),),
)


def check_mise(args: list[str]) -> str | None:
    words = parse_args(args, MISE_GLOBAL)[1]
    if words[:2] == ["tasks", "run"]:
        words = ["run", *words[2:]]
    if not words:
        return None
    tasks = words[1:] if words[0] in ("run", "r", "watch", "w") else words[:1]
    return README if "readme" in tasks else None


def check_program(args: list[str], ctx: Context) -> str | None:
    """gh-action-readme's own argv: only `gen` writes files."""
    operands = parse_args(args, GEN)[1]
    if not operands or operands[0] != "gen":
        return None
    return check_gen(args[args.index("gen") + 1 :], ctx)


def gen_filename(values: dict[str, str]) -> str:
    """The file gen writes: --output, else README.md for the md format, else not a README."""
    output_format = values.get("-f", values.get("--output-format", "md"))
    return values.get("--output") or ("README.md" if output_format == "md" else "")


def check_gen(args: list[str], ctx: Context) -> str | None:
    flags, operands, values = parse_args(args, GEN)
    filename = gen_filename(values)
    if not is_readme(filename):
        return None
    output_dir = values.get("-o", values.get("--output-dir", "."))
    if output_dir not in ("", "."):  # every README lands in output_dir
        return README if ctx.is_root_readme(os.path.join(ctx.resolve(output_dir), filename)) else None
    target = ctx.resolve(operands[0] if operands else ".")
    action_dir = os.path.dirname(target) if os.path.isfile(target) else target
    if ctx.is_root_readme(os.path.join(action_dir, filename)):
        return README
    # With -r, a README goes next to every action under action_dir.
    return README if "--recursive" in flags and ctx.holds_root(action_dir) else None


def check_go(args: list[str], ctx: Context) -> str | None:
    """go run ... gen ...: a build flag's value can be the word gen too (-tags gen), so
    the words after every gen are checked as gen's arguments."""
    if args[:1] == ["run"]:
        for i, word in enumerate(args):
            reason = check_gen(args[i + 1 :], ctx) if word == "gen" else None
            if reason:
                return reason
    return None


# --- dispatch -------------------------------------------------------------------------


LONG_VALUES = frozenset({"--rcfile", "--init-file", "--emulate"})  # bash's, and zsh's --emulate sh
END_OF_OPTIONS = ("--", "-")  # bash and dash take a lone - as --


def option_words(option: str) -> int:
    """How many words a shell option spans. An o or O that ends its cluster takes the next
    word, as the -o of `bash -euo pipefail -c STRING` does. Inside a cluster, as in -oc,
    bash and dash give it the next word too, but zsh the rest of the cluster, so no one
    reading is right and such a cluster is refused."""
    if option.startswith("--"):
        return 2 if option in LONG_VALUES else 1
    if any(letter in "oO" for letter in option[1:-1]):
        raise ValueError(f"bash and zsh read the o or O inside {option} apart; give it as -o NAME")
    return 2 if option[-1] in "oO" else 1


def check_shell(args: list[str], ctx: Context, depth: int) -> str | None:
    """bash -c 'STRING': STRING is a command line whatever it holds, even `>README.md`.
    The options end at -- or -, so in `bash -c -- '-x; git push -f'` the word after
    the -- is STRING, though it starts with -."""
    i, has_c = 0, False
    while i < len(args) and args[i].startswith(("-", "+")) and args[i] not in END_OF_OPTIONS:
        has_c |= not args[i].startswith("--") and "c" in args[i][1:]
        i += option_words(args[i])
    i += i < len(args) and args[i] in END_OF_OPTIONS
    return check_text(args[i], Context(ctx.cwd, ctx.root), depth + 1) if has_c and i < len(args) else None


def check_find(args: list[str], ctx: Context, depth: int) -> str | None:
    """find ... -exec CMD ... ; runs CMD."""
    for i, arg in enumerate(args):
        if arg in ("-exec", "-execdir", "-ok", "-okdir"):
            sub = args[i + 1 :]
            end = next((j for j, word in enumerate(sub) if word in (";", "+")), len(sub))
            reason = check_argv(sub[:end], ctx, depth)
            if reason:
                return reason
    return None


def check_dd(args: list[str], ctx: Context) -> str | None:
    return README if any(arg.startswith("of=") and ctx.writes_readme(arg[3:]) for arg in args) else None


# name -> check(args, ctx, depth). cd only moves ctx, against which later paths resolve.
HANDLERS = {
    "cd": lambda args, ctx, _depth: ctx.chdir(args[0] if args else "~"),
    "dd": lambda args, ctx, _depth: check_dd(args, ctx),
    "git": lambda args, _ctx, _depth: check_git(args),
    "sed": lambda args, _ctx, _depth: check_sed(args),
    "perl": lambda args, _ctx, _depth: check_perl(args),
    "mise": lambda args, _ctx, _depth: check_mise(args),
    "go": lambda args, ctx, _depth: check_go(args, ctx),
    "gh-action-readme": lambda args, ctx, _depth: check_program(args, ctx),
    "find": check_find,
    "eval": lambda args, ctx, depth: check_text(" ".join(args), Context(ctx.cwd, ctx.root), depth + 1),
}
HANDLERS |= dict.fromkeys(SHELLS, check_shell)
CHECKED = frozenset({*HANDLERS, *COPY_SPECS, *OPERAND_WRITERS, *WRAPPERS})

# The options that take a value, from `env --help` and `mise exec --help`.
ENV = Spec(short_values="uCSa", long_values=longs("unset chdir split-string argv0"))
MISE_EXEC = Spec(
    short_values="cjCE",
    long_values=longs(
        "command jobs cd env secrets allow-env allow-net allow-connect-port allow-read allow-write allow-unix"
    ),
)


def command_lines(name: str, args: list[str]) -> list[str]:
    """The option values a wrapper runs as command lines: env -S/--split-string, and
    mise exec -c/--command, whose options run up to `--` around its tool arguments."""
    if name == "env":
        values, keys = leading_options(args, ENV), ("-S", "--split-string")
    elif name == "mise":
        values, keys = parse_args(args, MISE_EXEC)[2], ("-c", "--command")
    else:
        return []
    return [values[key] for key in keys if key in values]


def check_wrapped(wrapper: str, args: list[str], ctx: Context, depth: int) -> str | None:
    """A wrapper's options are not parsed, so none can hide its command: every word
    naming a checked command is checked as the start of one. Other words are data,
    except the value of an option that holds a command line (see command_lines)."""
    if depth >= MAX_DEPTH:
        raise ValueError(TOO_DEEP)
    for line in command_lines(wrapper, args):
        reason = check_text(line, Context(ctx.cwd, ctx.root), depth + 1)
        if reason:
            return reason
    for i, word in enumerate(args):
        name = command_name(word)
        if name in CHECKED:
            reason = check_argv(args[i:], Context(ctx.cwd, ctx.root), depth + 1)
            if reason or wrapped(name, args[i + 1 :]) is not None:  # a wrapper's check covered every later word
                return reason
    return None


def check_argv(words: list[str], ctx: Context, depth: int) -> str | None:
    argv = words[unwrap_index(words) :]
    if not argv:
        return None
    name, args = command_name(argv[0]), argv[1:]
    inner = wrapped(name, args)
    if inner is not None:
        return check_wrapped(name, inner, ctx, depth)
    if name in COPY_SPECS:
        return README if any(map(ctx.writes_readme, copy_targets(name, args, ctx))) else None
    if name in OPERAND_WRITERS:
        return README if any(map(ctx.writes_readme, parse_args(args, OPERAND_WRITERS[name])[1])) else None
    handler = HANDLERS.get(name)
    return handler(args, ctx, depth) if handler else None


LEAVES = re.compile(r"\|(?!\|)|&(?!&)")  # an operator after a command: | out of it, or & to background it


class Scope(NamedTuple):
    """A group or subshell that is open."""

    opener: str  # the { or ( that opened it
    cwd: str  # the directory it began in
    apart: bool  # whether it runs in a subshell
    parens: int  # how many ( are open, this one included


def open_scopes(scopes: list[Scope], opener: str) -> int:
    """How many of the open scopes opener began."""
    parens = scopes[-1].parens if scopes else 0
    return parens if opener == "(" else len(scopes) - parens


def piped_into(before: str, end: int) -> bool:
    """Whether the operators in before[:end] end in | or |&, not ||, so what follows is piped into."""
    while end and before[end - 1] == "\n":
        end -= 1
    return before.endswith(("|", "|&"), 0, end) and not before.endswith(("||", "||&"), 0, end)


def check_command(command: Command, ctx: Context, depth: int, opened_in: set[str]) -> str | None:
    """Its redirects open in each directory of opened_in. A command that a pipe touches,
    or that runs in the background, runs in a subshell of its own, so a cd in it does not
    move the commands after it."""
    cwd = ctx.cwd
    writes = (
        Context(where, ctx.root).writes_readme(target)
        for op, target in command.redirects
        if ">" in op
        for where in opened_in
    )
    if any(writes):
        return README
    reason = check_argv(command.words, ctx, depth)
    if piped_into(command.before, len(command.before)) or LEAVES.match(command.after):
        ctx.cwd = cwd
    return reason


def close_scope(opener: str, ctx: Context, scopes: list[Scope], leaves: bool = False) -> None:
    """Closes the innermost scope opener began, and any left open inside it. The directory
    returns to where it began if it ran apart, or if it is piped out or backgrounded."""
    if not open_scopes(scopes, opener):
        return
    scope = scopes.pop()
    while scope.opener != opener:
        scope = scopes.pop()
    if scope.apart or leaves:
        ctx.cwd = scope.cwd


def enter_scopes(command: Command, ctx: Context, scopes: list[Scope]) -> None:
    """Each ( before a command opens a subshell and each ) closes one. Each { opens a
    group, which is a subshell too when piped into, and each literal } a command starts
    with closes one: a cd inside lasts until then. A case inside ( ... ) is refused,
    since its pattern's ) would read as the subshell's end; the lexer's opens_case also
    sees the case of `(time case ...`."""
    for i, char in enumerate(command.before):
        if char in "({":
            subshell = char == "("
            parens = open_scopes(scopes, "(") + subshell
            scopes.append(Scope(char, ctx.cwd, subshell or piped_into(command.before, i), parens))
        elif char == ")":
            close_scope("(", ctx, scopes)
    for _ in range(command.closers.count("}")):
        close_scope("{", ctx, scopes, bool(LEAVES.match(command.after)))
    if command.opens_case and open_scopes(scopes, "("):
        raise ValueError("a case inside ( ... ) is not read; run it outside the subshell")


def runs_elsewhere(command: Command, previous: Command | None) -> bool:
    """Whether command begins a function definition or a coproc. A function's body runs
    where the function is called, and a coproc in a subshell of its own, so after
    `f() { cd sub; }` or `coproc cd sub` bash is still where it was, while reading the cd
    in place would check the paths after it in sub. A body can be any compound command,
    as in `f() if ...; fi`, and where one ends is not read, so neither is followed. The
    ( ) of `a=()` follows an assignment, and assigns an empty array instead."""
    start = name_index(command.words)
    array = any(word.endswith("=") for word in (previous.words[-1:] if previous else []))
    named = command.words[start : start + 1] == ["function"]
    return named or "coproc" in command.words[:start] or (command.before.startswith("()") and not array)


def check_bodies(bodies: list[tuple[int, str]], ctx: Context, depth: int) -> str | None:
    """Checks each substitution body as a command line of its own, run from ctx's directory."""
    for _, body in bodies:
        reason = check_text(body, Context(ctx.cwd, ctx.root), depth + 1)
        if reason:
            return reason
    return None


def check_text(text: str, ctx: Context, depth: int = 0) -> str | None:
    if depth > MAX_DEPTH:  # fail closed rather than leave a nested command unchecked
        raise ValueError(TOO_DEEP)
    lexer = Lexer(text).run()
    bodies = sorted(lexer.substitutions, key=lambda sub: sub[0])
    commands = simple_commands(lexer.tokens)
    if any(map(runs_elsewhere, commands, [None, *commands])):
        raise ValueError(DEFERRED)
    done, scopes, visited = 0, [], {ctx.cwd}
    for command in commands:
        enter_scopes(command, ctx, scopes)
        # Bash opens the redirects of `} > f`, `fi > f` or `done > f` before the body runs,
        # in the directory the compound command began in. That is one this line has been
        # in, so those redirects are checked in each, which errs toward blocking.
        opened_in = visited if command.closers else {ctx.cwd}
        # A command's substitutions run just before it, in the directory it runs in,
        # so they are checked before a cd in it, or in an earlier command, moves ctx.
        due = bisect.bisect_right(bodies, command.end, key=lambda sub: sub[0])
        reason = check_bodies(bodies[done:due], ctx, depth) or check_command(command, ctx, depth, opened_in)
        if reason:
            return reason
        done = due
        visited.add(ctx.cwd)
    return check_bodies(bodies[done:], ctx, depth)


def main() -> int:
    payload = json.load(sys.stdin)
    command = payload.get("tool_input", {}).get("command", "")
    if not command:
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    try:
        reason = check_text(command, Context(os.path.realpath(cwd), repo_root(cwd)))
    except (ValueError, RecursionError) as err:  # each $( ) is lexed by a lexer of its own, so deep nesting recurses
        reason = f"the command could not be checked ({err}); simplify or fix its quoting."
    if reason:
        print(f"BLOCKED: {reason}")
        return BLOCKED_EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
