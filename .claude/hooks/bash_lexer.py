"""Split shell text into simple commands, for bash_command_scan.py.

Each simple command comes back as its argv and its redirects. The body of every
command substitution ($(...) or backticks) outside single quotes, of every process
substitution (<(...) or >(...)) outside quotes, and of every unquoted here-document's
substitutions, is collected so the caller can check it as a command of its own.
A construct this lexer cannot read raises ValueError, which the caller blocks on.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

OP_CHARS = frozenset(";&|()<>")
SPACE = frozenset(" \t\r")
# Words that can come before a command's name in the same simple command.
RESERVED = frozenset({"}", "!", "if", "then", "else", "elif", "do", "while", "until", "coproc"})
# Bash's `time` prefix, longest form first: -p, then -- after time or -p, end its options.
TIME_PREFIXES = (["time", "-p", "--"], ["time", "-p"], ["time", "--"], ["time"])
# Words that end a compound command, as `fi }` or `} done` ends two.
CLOSERS = frozenset({"}", "fi", "done", "esac"})


# --- lexing -------------------------------------------------------------------
# Not shlex: it has no command substitution or here-document, and it splits the
# fd of `2>README.md` into a word of its own, which would read as an operand.


@dataclass
class Token:
    kind: str  # "word", "op" or "nl"
    text: str
    quoted: bool = False
    expanded: bool = False  # holds a command substitution, as $(true)} does

    @property
    def literal(self) -> bool:
        """Whether bash can read this word as a reserved word: "}", \\} and $(true)} are
        commands named }, not the end of a group."""
        return not (self.quoted or self.expanded)

    def is_argument(self, words: list[Token], named: bool) -> bool:
        """Whether this token is a word of its command's argv, after the words so far.
        A literal { in command position opens a group instead, so what follows it
        is a command of its own; anywhere else, as in `git commit -m {`, it is an argument.
        named says the words are known to hold the command's name, so they are not read."""
        if self.kind != "word":
            return False
        return named or self.text != "{" or not self.literal or not command_position(words)


def command_position(words: list[Token]) -> bool:
    """Whether a word after these is where a command's name goes: after reserved words
    only, including any number of bash's `time` prefixes. Only a literal word is reserved.
    The { of `function f {` or `coproc name {` is not told apart, since the scanner refuses
    a function definition and a coproc whatever follows them."""
    return not from_name(words)


def from_name(words: list[Token]) -> list[str | None]:
    """The words from the command's name on, less any reserved word; None stands for a
    word that cannot be a reserved word."""
    names = [word.text if word.literal else None for word in words]
    names = [name for name in names if name not in RESERVED]
    return names[after_time(names) :]


def after_time(names: Sequence[str | None], i: int = 0) -> int:
    """The index after the `time` prefixes that start at i."""
    while names[i : i + 1] == ["time"]:
        i += len(next(prefix for prefix in TIME_PREFIXES if names[i : i + len(prefix)] == prefix))
    return i


@dataclass
class Lexer:
    """Splits shell text into tokens and collects command-substitution bodies, each
    with the index of the token it is part of, which places it in its command."""

    text: str
    pos: int = 0
    tokens: list[Token] = field(default_factory=list)
    substitutions: list[tuple[int, str]] = field(default_factory=list)  # (token index, body)
    heredocs: list[tuple[str, bool, bool, int]] = field(default_factory=list)  # ..., index of its <<
    closing: bool = False  # reads the body of a $(, <( or >(, and stops after the ) that ends it
    depth: int = 0  # the ( operators read so far, less the ); below 0 once closing's ) is read

    def run(self) -> Lexer:
        while self.pos < len(self.text) and not (self.closing and self.depth < 0):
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
        for delimiter, strip_tabs, quoted, index in self.heredocs:
            body = self.heredoc_body(delimiter, strip_tabs)
            if not quoted:  # the body is read here, after its line, but belongs to the << command
                self.substitutions += [(index, sub) for sub in scan_substitutions(body)]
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
            self.substitutions.append((len(self.tokens), body))
            self.tokens.append(Token("word", "/dev/fd/63"))
            return
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] in OP_CHARS:
            self.depth += {"(": 1, ")": -1}.get(self.text[self.pos], 0)
            self.pos += 1
            if self.at_process_substitution() or (self.closing and self.depth < 0):
                break
        text = fd_prefix + self.text[start : self.pos]
        self.tokens.append(Token("op", text))
        if text.endswith("<<") and not text.endswith("<<<"):  # <<< is a here-string
            self.heredoc_operator()

    def heredoc_operator(self) -> None:
        index = len(self.tokens) - 1  # the << just added
        strip_tabs = self.text.startswith("-", self.pos)
        self.pos += strip_tabs
        while self.pos < len(self.text) and self.text[self.pos] in SPACE:
            self.pos += 1
        delimiter = self.word()
        if delimiter is not None:
            self.heredocs.append((delimiter.text, strip_tabs, delimiter.quoted, index))

    def word(self) -> Token | None:
        chars: list[str] = []
        quoted, substitutions = False, len(self.substitutions)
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
        token = Token("word", text, quoted, len(self.substitutions) > substitutions)
        self.tokens.append(token)
        return token

    def word_char(self, char: str, chars: list[str]) -> bool:
        """Consumes one unit of a word into chars; returns whether it quoted. A line
        continuation is removed and quotes nothing, so `}\\<newline>;` still ends a group."""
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
            escaped = self.text[self.pos + 1 : self.pos + 2]
            chars.append(escaped.replace("\n", ""))
            self.pos += 2
            return escaped != "\n"
        if char in "$`" and self.substitution(char):
            return False
        chars.append(char)
        self.pos += 1
        return False

    def double_quoted(self) -> str:
        """The text of the "..." at pos. A line continuation is removed here too, so
        "READ\\<newline>ME.md" is README.md."""
        chars = []
        self.pos += 1
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char == '"':
                self.pos += 1
                return "".join(chars)
            if char == "\\":
                chars.append(self.text[self.pos + 1 : self.pos + 2].replace("\n", ""))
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
        self.substitutions.append((len(self.tokens), body))  # the index the word being read gets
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
    """Returns the body of the $(, <( or >( at pos and its end. A lexer of its own finds
    the ) that ends it, so a ) in a quote, a comment or a here-document does not, as in
    bash. A body that holds a case is refused: a case pattern's ) would read as the end,
    and the rest of the case would go unchecked. Only the lexer tells a case from its
    look-alikes: `ca\\<newline>se` is one, and an `esac` in a comment, a quote or a
    pattern (`x | esac)`) closes none, so no case is let through."""
    opener, body = text[pos : pos + 2], Lexer(text, pos + 2, closing=True).run()
    if body.depth >= 0:
        raise ValueError(f"unterminated {opener}")
    if any(command.opens_case for command in simple_commands(body.tokens)):
        raise ValueError(f"a case inside {opener} ... ) is not read; run it outside the substitution")
    return text[pos + 2 : body.pos - 1], body.pos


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


@dataclass
class Command:
    """A simple command: its argv, its [(redirect operator, target)], the index of the
    token that ends it, the operators before it (since the previous command) and
    after it, which say whether it runs in a subshell, the compound commands it ends:
    the literal CLOSERS its argv starts with, and whether its name is a literal case."""

    words: list[str]
    redirects: list[tuple[str, str]]
    end: int
    before: str
    after: str = ""
    closers: list[str] = field(default_factory=list)
    opens_case: bool = False

    @classmethod
    def of(
        cls, words: list[Token], redirects: list[tuple[str, str]], end: int, before: str, after: str = ""
    ) -> Command:
        ends = next((n for n, word in enumerate(words) if word.text not in CLOSERS or not word.literal), len(words))
        closers = [word.text for word in words[:ends]]
        opens_case = from_name(words)[:1] == ["case"]
        return cls([word.text for word in words], redirects, end, before, after, closers, opens_case)


def simple_commands(tokens: list[Token]) -> list[Command]:
    """Groups tokens into simple commands, leaving out empty ones. A { that is an argument
    comes after its command's name, so once one is read the words are not searched again."""
    commands, words, redirects, before, named, i = [], [], [], "", False, 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if token.is_argument(words, named):
            words.append(token)
            named |= token.text == "{"
        elif "<" in token.text or ">" in token.text:
            has_target = i < len(tokens) and tokens[i].kind == "word"
            redirects.append((token.text, tokens[i].text if has_target else ""))
            i += has_target
        else:
            if words or redirects:
                commands.append(Command.of(words, redirects, i - 1, before, token.text))
                before = ""
            before += token.text
            words, redirects, named = [], [], False
    return commands + [Command.of(words, redirects, len(tokens), before)] * bool(words or redirects)
