"""Split shell text into simple commands, for bash_command_scan.py.

Each simple command comes back as its argv and its redirects. The body of every
command substitution ($(...) or backticks) outside single quotes, of every process
substitution (<(...) or >(...)) outside quotes, and of every unquoted here-document's
substitutions, is collected so the caller can check it as a command of its own.
A construct this lexer cannot read raises ValueError, which the caller blocks on.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from dataclasses import dataclass, field

OP_CHARS = frozenset(";&|()<>")
SPACE = frozenset(" \t\r")
# Words that can come before a command's name in the same simple command.
RESERVED = frozenset({"{", "}", "!", "if", "then", "else", "elif", "do", "while", "until"})
BEFORE_NAME = RESERVED | {"time", "-p", "--"}  # bash's `time` keyword takes -p and --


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


@dataclass
class Lexer:
    """Splits shell text into tokens and collects the bodies of its substitutions."""

    text: str
    pos: int = 0
    tokens: list[Token] = field(default_factory=list)
    substitutions: list[str] = field(default_factory=list)
    heredocs: list[tuple[str, bool, bool]] = field(default_factory=list)  # (delimiter, strips tabs, quoted)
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
            self.depth += {"(": 1, ")": -1}.get(self.text[self.pos], 0)
            self.pos += 1
            if self.at_process_substitution() or (self.closing and self.depth < 0):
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
    """Returns the body of the $(, <( or >( at pos and its end. A lexer of its own finds
    the ) that ends it, so a ) in a quote, a comment or a here-document does not, as in
    bash. A body that holds a case is refused: a case pattern's ) would read as the end,
    and the rest of the case would go unchecked. Only the lexer tells a case from its
    look-alikes: `ca\\<newline>se` is one, and an `esac` in a comment, a quote or a
    pattern (`x | esac)`) closes none, so no case is let through. A coproc and a function
    are refused too, since the case of `function f { case ...` does not look like one."""
    opener, body = text[pos : pos + 2], Lexer(text, pos + 2, closing=True).run()
    if body.depth >= 0:
        raise ValueError(f"unterminated {opener}")
    unread = {command.keyword for command in simple_commands(body.tokens)} & {"case", "coproc", "function"}
    if unread:
        raise ValueError(f"a {min(unread)} inside {opener} ... ) is not read; run it outside the substitution")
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
    """A simple command: its argv and its [(redirect operator, target)]."""

    words: list[str]
    redirects: list[tuple[str, str]]
    keyword: str  # its name, if that is a literal word, so a shell keyword such as case is one

    @classmethod
    def of(cls, words: list[Token], redirects: list[tuple[str, str]]) -> Command:
        name = next((word for word in words if not (word.literal and word.text in BEFORE_NAME)), None)
        return cls([word.text for word in words], redirects, name.text if name and name.literal else "")


def simple_commands(tokens: list[Token]) -> list[Command]:
    """Groups tokens into simple commands, leaving out empty ones. A { or } is a word of its
    command, since only its position tells it from an argument, as in `git commit -m {`."""
    commands, words, redirects, i = [], [], [], 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if token.kind == "word":
            words.append(token)
        elif "<" in token.text or ">" in token.text:
            has_target = i < len(tokens) and tokens[i].kind == "word"
            redirects.append((token.text, tokens[i].text if has_target else ""))
            i += has_target
        else:
            commands.append(Command.of(words, redirects))
            words, redirects = [], []
    commands.append(Command.of(words, redirects))
    return [command for command in commands if command.words or command.redirects]


def words_before_parens(tokens: list[Token]) -> Iterator[list[str]]:
    """The words right before each () or ( ), except that of `a=()`, an empty array."""
    words: list[str] = []
    for i, token in enumerate(tokens):
        if token.kind == "word":
            words.append(token.text)
            continue
        op = "".join(after.text for after in tokens[i : i + 2] if after.kind == "op") if token.kind == "op" else ""
        if op.startswith("()") and not (words and words[-1].endswith("=")):
            yield words
        elif "()" in op[1:]:
            yield []
        words = []


def defined_functions(tokens: list[Token], commands: list[Command]) -> set[str]:
    """The names of the functions that a line defines, from its tokens and commands. zsh's
    `() { ...; } x` has no name, and takes its arguments after the body, so it is refused."""
    definitions = list(words_before_parens(tokens))
    for command in commands:
        if command.keyword == "function":
            after = command.words[command.words.index("function") + 1 :]
            definitions.append(list(itertools.takewhile("{".__ne__, after)))
    if [] in definitions:
        raise ValueError("a function without a name is not read; name it")
    return set(itertools.chain(*definitions)) - BEFORE_NAME - {"function"}
