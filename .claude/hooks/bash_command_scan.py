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
The directory a command runs in is not worked out: after a cd, a path is checked
from each directory the line names, and by its name (see Context).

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

import functools
import itertools
import json
import os
import re
import sys
from dataclasses import dataclass, field, replace

from bash_lexer import BEFORE_NAME, RESERVED, Command, Lexer, defined_functions, simple_commands

BLOCKED_EXIT = 3
MAX_DEPTH = 5
TOO_DEEP = f"commands nested more than {MAX_DEPTH} deep"
ARGUMENTS = "the arguments given to a function the line defines are not followed; write them out in its body"

NO_VERIFY = "--no-verify skips required git hooks (git-conduct.md). Fix the underlying hook failure instead."
COMMIT_N = "git commit -n skips required git hooks (git-conduct.md). Fix the underlying hook failure instead."
FORCE_PUSH = "force-push is prohibited (git-conduct.md). Use a new branch or a revert commit."
SIGNOFF = "-s/--signoff generates a Signed-off-by trailer (no-commit-bylines.md). Remove it."
README = "README.md is protected (readme-protection.md). Do not write it from Bash; use /tmp/ or testdata/."

ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
MOVES = re.compile(r"\b(?:cd|chdir|pushd|popd)\b|^-C")  # a word that can change the directory, as in `env -C ..`


# --- context ------------------------------------------------------------------


@dataclass(frozen=True)
class Context:
    """The directories a command can run in, as far as the line's words say: where it starts,
    and each one named beside a cd. Only a shell knows the others, as in `cd "$D"`, so once
    moves is set, a relative path that could lead somewhere protected counts as doing so."""

    dirs: frozenset[str]
    root: str | None
    moves: bool = False  # whether the line can change the directory
    functions: set[str] = field(default_factory=set)  # those the line defines so far, nested text included

    def resolve(self, path: str) -> set[str]:
        """The real paths that path can name: one from each directory and, if it is relative,
        the targets of the repository's symlinks with its name, whatever directory they are in."""
        found = {os.path.realpath(os.path.join(cwd, os.path.expanduser(path))) for cwd in self.dirs}
        name = os.path.basename(path.rstrip("/")).lower()
        return found | links(self.root).get(name, set()) if is_relative(path) else found

    def is_dir(self, path: str) -> bool:
        return path.endswith("/") or any(map(os.path.isdir, self.resolve(path))) or self.reaches_root(path)

    def writes_readme(self, path: str) -> bool:
        """Whether writing path writes a README.md: cp, tee and > follow a symlink to one.
        rm, mv and ln replace the link instead, so for them this errs toward blocking."""
        return is_readme(path) or any(map(is_readme, self.resolve(path)))

    def reaches_root(self, directory: str, inside: bool = False) -> bool:
        """Whether directory is the repository root or, with inside, holds it. After a cd,
        a relative one can be where its last part is ., .. or the name of such a directory."""
        if self.root is None:
            return False
        if self.moves and is_relative(directory):
            names = self.root.split("/") if inside else [os.path.basename(self.root)]
            if os.path.basename(directory.rstrip("/")) in ("", ".", "..", *names):
                return True
        found = self.resolve(directory)
        return self.root in found or (inside and any(self.root.startswith(d.rstrip("/") + "/") for d in found))

    def writes_root_readme(self, path: str) -> bool:
        """Whether path, which names a README.md, is the one in the repository root."""
        return self.reaches_root(os.path.dirname(path)) or self.root in map(os.path.dirname, self.resolve(path))

    def links_root_readme(self, directory: str, name: str) -> bool:
        """Whether a symlink called name, anywhere under directory, leads to the root README.md."""
        targets = (links(found).get(name.lower(), set()) for found in self.resolve(directory))
        return any(is_readme(path) and os.path.dirname(path) == self.root for path in itertools.chain(*targets))


@functools.cache
def links(root: str | None) -> dict[str, set[str]]:
    """The symlinks under root: the real paths they lead to, by their names in lower case."""
    found: dict[str, set[str]] = {}
    for parent, dirs, files in os.walk(root or os.devnull):
        for path in (os.path.join(parent, name) for name in dirs + files):
            if os.path.islink(path):
                found.setdefault(os.path.basename(path).lower(), set()).add(os.path.realpath(path))
    return found


def after_moves(commands: list[Command], ctx: Context) -> Context:
    """ctx with each existing directory that a command which can change the directory names,
    from every one known before it, and the home directory, where a bare cd goes."""
    moving = [command.words for command in commands if any(map(MOVES.search, command.words))]
    dirs = set(ctx.dirs)
    for words in moving:
        for word in ("~", *words, *" ".join(words).split()):  # split, for `eval "cd sub"`
            paths = {os.path.realpath(os.path.join(cwd, os.path.expanduser(word))) for cwd in dirs}
            dirs |= set(filter(os.path.isdir, paths))
    return replace(ctx, dirs=frozenset(dirs), moves=True) if moving else ctx


def is_relative(path: str) -> bool:
    return not os.path.isabs(os.path.expanduser(path))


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
WRAPPERS |= {"coproc", "function"}  # their first command can follow a name and a {
BEFORE_CALL = BEFORE_NAME | {"coproc"}  # what can come before the name of a function in a call to it
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
GNU_PREFIXED = frozenset({"cp", "mv", "ln", "install", "tee", "truncate", "rm", "unlink", "shred", "dd", "sed"})


def command_name(word: str) -> str:
    name = os.path.basename(word.lstrip("\\"))
    return name[1:] if name.startswith("g") and name[1:] in GNU_PREFIXED else name


def unwrap(words: list[str]) -> list[str]:
    """Strips the leading assignments and reserved words."""
    i = 0
    while i < len(words) and (ASSIGNMENT.match(words[i]) or words[i] in RESERVED):
        i += 1
    return words[i:]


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

COPY = Spec(
    short_flags={"l": "link", "s": "link", "r": "recursive", "R": "recursive", "a": "recursive", "T": "as-file"},
    short_values="St",
    long_values=longs("suffix target-directory"),
    long_flags=(
        ("--link", "link", len("--l")),
        ("--symbolic-link", "link", len("--sy")),
        ("--recursive", "recursive", len("--rec")),
        ("--archive", "recursive", len("--ar")),
        ("--no-target-directory", "as-file", len("--no-t")),
    ),
)
INSTALL = Spec(short_values="gmoSt", long_values=longs("group mode owner suffix target-directory strip-program"))
COPY_SPECS = {"cp": COPY, "mv": COPY, "ln": COPY, "install": INSTALL}
# Every operand of these is written or removed.
OPERAND_WRITERS = {"tee": Spec(), "rm": Spec(), "unlink": Spec(), "link": Spec()}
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


def copied_as(source: str) -> str:
    """The name source gets in the directory it is copied to: `.`, so its contents land there,
    for `dir/.`, for `dir/..` and, since BSD's cp does so where GNU's does not, for `dir/`."""
    name = os.path.basename(source)
    return "." if name in ("", "..") else name


def copies(name: str, args: list[str], ctx: Context) -> tuple[set[str], list[str], str, list[str]]:
    """The flags, sources and destination of a cp/mv/ln/install command, and the path each
    source is written to."""
    flags, sources, values = parse_args(args, COPY_SPECS[name])
    dest = values.get("-t", values.get("--target-directory"))
    into = dest is not None
    if dest is None:
        *sources, dest = [*sources, "."] if name == "ln" and len(sources) == 1 else sources or [""]
        into = "as-file" not in flags and ctx.is_dir(dest)
    return flags, sources, dest, [os.path.join(dest, copied_as(source)) if into else dest for source in sources]


def check_copy(name: str, args: list[str], ctx: Context) -> str | None:
    """The destination counts as a file even where it is a directory, since it can be either,
    depending on the directory the line is in by then. mv also removes its sources, and a
    new link leads to them, so a write through it writes them. A directory copied onto the
    root can bring a README.md along; it is not looked for, since an earlier command on
    the line can make one."""
    flags, sources, dest, paths = copies(name, args, ctx)
    linked = sources if name in ("mv", "ln") or "link" in flags else []
    onto_root = "recursive" in flags and any(map(ctx.reaches_root, paths))
    return README if onto_root or any(map(ctx.writes_readme, [dest, *paths, *linked])) else None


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


def gen_sources(operands: list[str], ctx: Context) -> list[str]:
    """The directory of the action gen reads, where it writes unless told otherwise: two if
    the operand can be both a file and a directory. gen takes a .yml in any case; after a
    cd, one that is not found is taken for a file."""
    target = operands[0] if operands else "."
    found = ctx.resolve(target)
    directory = any(map(os.path.isdir, found))
    named_file = target.lower().endswith((".yml", ".yaml")) and (ctx.moves or not directory)
    if not named_file and not any(map(os.path.isfile, found)):
        return [target]
    return [os.path.dirname(target), target] if directory else [os.path.dirname(target)]


def writes_below(directory: str, filename: str, ctx: Context) -> bool:
    """Whether gen -r, which writes filename next to every action under directory, can write
    the root README.md."""
    holds_root = is_readme(filename) and ctx.reaches_root(directory, inside=True)
    return holds_root or ctx.links_root_readme(directory, filename)


def check_gen(args: list[str], ctx: Context) -> str | None:
    flags, operands, values = parse_args(args, GEN)
    filename, output_dir = gen_filename(values), values.get("-o", values.get("--output-dir", "."))
    shared = output_dir not in ("", ".")  # every file lands in output_dir, not next to its action
    dirs = [output_dir] if shared else gen_sources(operands, ctx)
    writes = ctx.writes_root_readme if is_readme(filename) else ctx.writes_readme
    if any(writes(os.path.join(directory, filename)) for directory in dirs):
        return README
    if shared or "--recursive" not in flags:
        return None
    return README if any(writes_below(directory, filename, ctx) for directory in dirs) else None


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
    return check_text(args[i], ctx, depth + 1) if has_c and i < len(args) else None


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


# name -> check(args, ctx, depth)
HANDLERS = {
    "dd": lambda args, ctx, _depth: check_dd(args, ctx),
    "git": lambda args, _ctx, _depth: check_git(args),
    "sed": lambda args, _ctx, _depth: check_sed(args),
    "perl": lambda args, _ctx, _depth: check_perl(args),
    "mise": lambda args, _ctx, _depth: check_mise(args),
    "go": lambda args, ctx, _depth: check_go(args, ctx),
    "gh-action-readme": lambda args, ctx, _depth: check_program(args, ctx),
    "find": check_find,
    "eval": lambda args, ctx, depth: check_text(" ".join(args), ctx, depth + 1),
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
        reason = check_text(line, ctx, depth + 1)
        if reason:
            return reason
    for i, word in enumerate(args):
        name = command_name(word)
        if name in CHECKED:
            reason = check_argv(args[i:], ctx, depth + 1)
            if reason or wrapped(name, args[i + 1 :]) is not None:  # a wrapper's check covered every later word
                return reason
    return None


def check_argv(words: list[str], ctx: Context, depth: int) -> str | None:
    argv = unwrap(words)
    if not argv:
        return None
    name, args = command_name(argv[0]), argv[1:]
    inner = wrapped(name, args)
    if inner is not None:
        return check_wrapped(name, inner, ctx, depth)
    if name in COPY_SPECS:
        return check_copy(name, args, ctx)
    if name in OPERAND_WRITERS:
        return README if any(map(ctx.writes_readme, parse_args(args, OPERAND_WRITERS[name])[1])) else None
    handler = HANDLERS.get(name)
    return handler(args, ctx, depth) if handler else None


def passes_arguments(words: list[str], functions: set[str]) -> bool:
    """Whether words call one of functions with an argument, be it as the first command of a
    group, as in `function g { f x`. How a function reads its arguments is not looked at:
    bash and zsh have many ways, such as $1, ${!#}, $argv and `for a; do`."""
    starts = [words, words[words.index("{") + 1 :]] if "{" in words else [words]
    for start in starts:
        call = list(itertools.dropwhile(lambda word: word in BEFORE_CALL or ASSIGNMENT.match(word), start))
        if len(call) > 1 and call[0] in functions:
            return True
    return False


def check_command(command: Command, ctx: Context, depth: int) -> str | None:
    if passes_arguments(command.words, ctx.functions):
        raise ValueError(ARGUMENTS)
    if any(">" in op and ctx.writes_readme(target) for op, target in command.redirects):
        return README
    return check_argv(command.words, ctx, depth)


def check_text(text: str, ctx: Context, depth: int = 0) -> str | None:
    if depth > MAX_DEPTH:  # fail closed rather than leave a nested command unchecked
        raise ValueError(TOO_DEEP)
    lexer = Lexer(text).run()
    commands = simple_commands(lexer.tokens)
    ctx = after_moves(commands, ctx)
    ctx.functions.update(defined_functions(lexer.tokens, commands))
    bodies = (check_text(body, ctx, depth + 1) for body in lexer.substitutions)
    reasons = itertools.chain(bodies, (check_command(command, ctx, depth) for command in commands))
    return next(filter(None, reasons), None)


def main() -> int:
    payload = json.load(sys.stdin)
    command = payload.get("tool_input", {}).get("command", "")
    if not command:
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    try:
        reason = check_text(command, Context(frozenset({os.path.realpath(cwd)}), repo_root(cwd)))
    except (ValueError, RecursionError) as err:  # each $( ) is lexed by a lexer of its own, so deep nesting recurses
        reason = f"the command could not be checked ({err}); simplify or fix its quoting."
    if reason:
        print(f"BLOCKED: {reason}")
        return BLOCKED_EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
