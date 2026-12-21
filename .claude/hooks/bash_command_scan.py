#!/usr/bin/env python3
"""Check a Bash tool call for prohibited git options and README.md writes.

Called by pre-bash-dangerous-guard.sh with the Claude Code hook payload (JSON)
on stdin. The command is split into simple commands, each with its own argv,
so an option is judged by the command it belongs to: a `-n` inside a commit
message, or the `-f` of an `rm` later in a chain, is not a git option. Quotes,
comments, line continuations and here-documents are understood; the text of a
command substitution ($(...) or backticks) outside single quotes, of a process
substitution (<(...) or >(...)) outside quotes, and of an unquoted
here-document, is checked as a command of its own, since the shell runs it.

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

import json
import os
import re
import sys
from dataclasses import dataclass, field

BLOCKED_EXIT = 3
MAX_DEPTH = 5
TOO_DEEP = f"commands nested more than {MAX_DEPTH} deep"

NO_VERIFY = "--no-verify skips required git hooks (git-conduct.md). Fix the underlying hook failure instead."
COMMIT_N = "git commit -n skips required git hooks (git-conduct.md). Fix the underlying hook failure instead."
FORCE_PUSH = "force-push is prohibited (git-conduct.md). Use a new branch or a revert commit."
SIGNOFF = "-s/--signoff generates a Signed-off-by trailer (no-commit-bylines.md). Remove it."
README = "README.md is protected (readme-protection.md). Do not write it from Bash; use /tmp/ or testdata/."

OP_CHARS = frozenset(";&|()<>")
SPACE = frozenset(" \t\r")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


# --- lexing -------------------------------------------------------------------
# Not shlex: it has no command substitution or here-document, and it splits the
# fd of `2>README.md` into a word of its own, which would read as an operand.


@dataclass
class Token:
    kind: str  # "word", "op" or "nl"
    text: str
    quoted: bool = False

    @property
    def argument(self) -> bool:
        """A word of an argv. An unquoted { opens a group instead, so what follows
        it is a command of its own: the body of `function f { ...; }` or
        `coproc name { ...; }`."""
        return self.kind == "word" and (self.text != "{" or self.quoted)


@dataclass
class Lexer:
    """Splits shell text into tokens and collects command-substitution bodies."""

    text: str
    pos: int = 0
    tokens: list[Token] = field(default_factory=list)
    substitutions: list[str] = field(default_factory=list)
    heredocs: list[tuple[str, bool, bool]] = field(default_factory=list)

    def run(self) -> Lexer:
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char in SPACE:
                self.pos += 1
            elif self.text.startswith("\\\n", self.pos):  # line continuation
                self.pos += 2
            elif char == "\n":
                self.newline()
            elif char == "#":
                self.comment()
            elif char in OP_CHARS:
                self.operator("")
            else:
                self.word()
        return self

    def newline(self) -> None:
        self.tokens.append(Token("nl", "\n"))
        self.pos += 1
        for delimiter, strip_tabs, quoted in self.heredocs:
            body = self.heredoc_body(delimiter, strip_tabs)
            if not quoted:
                self.substitutions += scan_substitutions(body)
        self.heredocs = []

    def heredoc_body(self, delimiter: str, strip_tabs: bool) -> str:
        lines = []
        while self.pos < len(self.text):
            end = self.text.find("\n", self.pos)
            end = len(self.text) if end < 0 else end
            line = self.text[self.pos : end]
            self.pos = end + 1
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                break
            lines.append(line)
        return "\n".join(lines)

    def comment(self) -> None:
        end = self.text.find("\n", self.pos)
        self.pos = len(self.text) if end < 0 else end

    def at_process_substitution(self) -> bool:
        return self.text.startswith(("<(", ">("), self.pos)

    def operator(self, fd_prefix: str) -> None:
        if self.at_process_substitution():  # bash runs the body and passes a /dev/fd path as the word
            body, self.pos = capture_paren(self.text, self.pos)
            self.substitutions.append(body)
            self.tokens.append(Token("word", "/dev/fd/63"))
            return
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] in OP_CHARS:
            self.pos += 1
            if self.at_process_substitution():
                break
        text = fd_prefix + self.text[start : self.pos]
        self.tokens.append(Token("op", text))
        if text.endswith("<<") and not text.endswith("<<<"):  # <<< is a here-string
            self.heredoc_operator()

    def heredoc_operator(self) -> None:
        strip_tabs = self.text.startswith("-", self.pos)
        self.pos += strip_tabs
        while self.pos < len(self.text) and self.text[self.pos] in SPACE:
            self.pos += 1
        delimiter = self.word()
        if delimiter is not None:
            self.heredocs.append((delimiter.text, strip_tabs, delimiter.quoted))

    def word(self) -> Token | None:
        chars: list[str] = []
        quoted = False
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char in SPACE or char == "\n" or char in OP_CHARS:
                break
            quoted |= self.word_char(char, chars)
        text = "".join(chars)
        redirect = self.text.startswith(("<", ">"), self.pos) and not self.at_process_substitution()
        if text.isdigit() and not quoted and redirect:  # 2>x redirects; 2>(x) is the word 2/dev/fd/63
            self.operator(text)
            return None
        token = Token("word", text, quoted)
        self.tokens.append(token)
        return token

    def word_char(self, char: str, chars: list[str]) -> bool:
        """Consumes one unit of a word into chars; returns whether it quoted."""
        if char == "'":
            end = self.text.find("'", self.pos + 1)
            if end < 0:
                raise ValueError("unterminated single quote")
            chars.append(self.text[self.pos + 1 : end])
            self.pos = end + 1
            return True
        if char == '"':
            chars.append(self.double_quoted())
            return True
        if char == "\\":
            chars.append(self.text[self.pos + 1 : self.pos + 2].replace("\n", ""))
            self.pos += 2
            return True
        if char in "$`" and self.substitution(char):
            return False
        chars.append(char)
        self.pos += 1
        return False

    def double_quoted(self) -> str:
        chars = []
        self.pos += 1
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char == '"':
                self.pos += 1
                return "".join(chars)
            if char == "\\":
                chars.append(self.text[self.pos + 1 : self.pos + 2])
                self.pos += 2
            elif not (char in "$`" and self.substitution(char)):
                chars.append(char)
                self.pos += 1
        raise ValueError("unterminated double quote")

    def substitution(self, char: str) -> bool:
        """Captures $(...) or `...` at pos; returns False if there is none."""
        if char == "$" and not self.text.startswith("$(", self.pos):
            return False
        body, self.pos = capture_substitution(self.text, self.pos)
        self.substitutions.append(body)
        return True


def capture_substitution(text: str, pos: int) -> tuple[str, int]:
    """Returns the body of the $(...) or `...` starting at pos, and its end."""
    return capture_backquote(text, pos) if text[pos] == "`" else capture_paren(text, pos)


def capture_backquote(text: str, pos: int) -> tuple[str, int]:
    end = pos + 1
    while end < len(text) and text[end] != "`":
        end += 2 if text[end] == "\\" else 1
    if end >= len(text):
        raise ValueError("unterminated backquote")
    return text[pos + 1 : end], end + 1


def capture_paren(text: str, pos: int) -> tuple[str, int]:
    """Returns the body of the $(, <( or >( at pos and its end."""
    depth, end, quote = 1, pos + 2, ""
    while end < len(text) and depth:
        char = text[end]
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        else:
            depth += {"(": 1, ")": -1}.get(char, 0)
        end += 2 if char == "\\" and quote != "'" else 1
    if depth:
        raise ValueError(f"unterminated {text[pos : pos + 2]}")
    return text[pos + 2 : end - 1], end


def scan_substitutions(text: str) -> list[str]:
    """Bodies of every $(...) and `...` in text (an unquoted here-document)."""
    bodies, pos = [], 0
    while pos < len(text):
        if text[pos] == "\\":
            pos += 2
        elif text[pos] == "`" or text.startswith("$(", pos):
            body, pos = capture_substitution(text, pos)
            bodies.append(body)
        else:
            pos += 1
    return bodies


def simple_commands(tokens: list[Token]) -> list[tuple[list[str], list[tuple[str, str]]]]:
    """Groups tokens into simple commands: (argv, [(redirect operator, target)])."""
    commands, words, redirects, i = [], [], [], 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if token.argument:
            words.append(token.text)
        elif "<" in token.text or ">" in token.text:
            has_target = i < len(tokens) and tokens[i].kind == "word"
            redirects.append((token.text, tokens[i].text if has_target else ""))
            i += has_target
        else:
            commands.append((words, redirects))
            words, redirects = [], []
    commands.append((words, redirects))
    return [command for command in commands if command[0] or command[1]]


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

RESERVED = frozenset({"}", "!", "if", "then", "else", "elif", "do", "while", "until", "coproc"})
# Commands that run a command taken from their arguments (a shell's from -c); see check_wrapped.
WRAPPERS = frozenset("time command builtin exec nohup env sudo doas nice timeout stdbuf xargs".split())
WRAPPERS |= {"bash", "sh", "zsh", "dash", "ksh"}
GNU_PREFIXED = frozenset({"cp", "mv", "ln", "install", "tee", "truncate", "rm", "unlink", "shred", "dd", "sed"})
# The option name before a value attached to it: --split-string=..., -S...
OPTION_PREFIX = re.compile(r"^(--[\w-]+=|-[A-Za-z])")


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


def parse_long(arg: str, rest: list[str], spec: Spec, flags: set[str], values: dict[str, str]) -> int:
    name, has_value, value = arg.partition("=")
    for full, flag, shortest in spec.long_flags:
        if len(name) >= shortest and full.startswith(name):
            flags.add(flag)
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
GO_BUILD_FLAGS = "C p o ldflags gcflags asmflags tags mod modfile overlay pgo exec"
GO_BUILD_VALUES = frozenset("-" + flag for flag in GO_BUILD_FLAGS.split())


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
    if args[:1] != ["run"]:
        return None
    i = 1
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GO_BUILD_VALUES else 1
    if i < len(args) and args[i].endswith(".go"):
        while i < len(args) and args[i].endswith(".go"):
            i += 1
    else:
        i += 1
    return check_program(args[i:], ctx)


# --- dispatch -------------------------------------------------------------------------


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
CHECKED = frozenset({*HANDLERS, *COPY_SPECS, *OPERAND_WRITERS, *WRAPPERS})


def check_wrapped(args: list[str], ctx: Context, depth: int) -> str | None:
    """A wrapper's options are not parsed, so none can hide its command: every word
    naming a checked command is checked as the start of one, and a word holding a
    space (bash -c '...', env -S '...', mise exec -c '...') as a command line."""
    if depth >= MAX_DEPTH:
        raise ValueError(TOO_DEEP)
    for i, word in enumerate(args):
        name = command_name(word)
        if re.search(r"\s", word):
            reason = check_text(OPTION_PREFIX.sub("", word), Context(ctx.cwd, ctx.root), depth + 1)
        elif name in CHECKED:
            reason = check_argv(args[i:], Context(ctx.cwd, ctx.root), depth + 1)
            if wrapped(name, args[i + 1 :]) is not None:  # that check covered every later word
                return reason
        else:
            continue
        if reason:
            return reason
    return None


def check_argv(words: list[str], ctx: Context, depth: int) -> str | None:
    argv = unwrap(words)
    if not argv:
        return None
    name, args = command_name(argv[0]), argv[1:]
    inner = wrapped(name, args)
    if inner is not None:
        return check_wrapped(inner, ctx, depth)
    if name in COPY_SPECS:
        return README if any(map(ctx.writes_readme, copy_targets(name, args, ctx))) else None
    if name in OPERAND_WRITERS:
        return README if any(map(ctx.writes_readme, parse_args(args, OPERAND_WRITERS[name])[1])) else None
    handler = HANDLERS.get(name)
    return handler(args, ctx, depth) if handler else None


def check_text(text: str, ctx: Context, depth: int = 0) -> str | None:
    if depth > MAX_DEPTH:  # fail closed rather than leave a nested command unchecked
        raise ValueError(TOO_DEEP)
    lexer = Lexer(text).run()
    for words, redirects in simple_commands(lexer.tokens):
        if any(">" in op and ctx.writes_readme(target) for op, target in redirects):
            return README
        reason = check_argv(words, ctx, depth)
        if reason:
            return reason
    for body in lexer.substitutions:
        reason = check_text(body, Context(ctx.cwd, ctx.root), depth + 1)
        if reason:
            return reason
    return None


def main() -> int:
    payload = json.load(sys.stdin)
    command = payload.get("tool_input", {}).get("command", "")
    if not command:
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    try:
        reason = check_text(command, Context(os.path.realpath(cwd), repo_root(cwd)))
    except ValueError as err:
        reason = f"the command could not be checked ({err}); simplify or fix its quoting."
    if reason:
        print(f"BLOCKED: {reason}")
        return BLOCKED_EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
