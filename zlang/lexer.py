"""Tokenizer for Z-Lang.

The language has no comment syntax at all, which keeps the scanner free of
lookahead states and makes it trivially portable to the Z-Lang bootstrap.

The scanner is a single pass over the source string. Whitespace is skipped
without producing tokens, every token records its 1-based line and column, and
the stream always terminates with a single ``eof`` token.
"""

from __future__ import annotations

from typing import Dict, FrozenSet, List, NoReturn, Tuple, Union

from .errors import ZLangError

#: Words reserved by the grammar; they can never be used as identifiers.
KEYWORDS: FrozenSet[str] = frozenset(
    [
        "int",
        "byte",
        "if",
        "else",
        "while",
        "return",
        "break",
        "continue",
        "print",
        "putc",
        "getc",
        "exit",
    ]
)

#: Operators spelled with two characters. They are matched before the
#: single character table so that ``==`` never scans as two ``=`` tokens.
TWO_CHAR_OPERATORS: Tuple[str, ...] = (
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
)

#: Operators and separators spelled with one character. ``&`` and ``|`` are
#: deliberately absent: Z-Lang has no bitwise operators.
ONE_CHAR_OPERATORS: FrozenSet[str] = frozenset("(){}[];,=+-*/%!<>")

#: Escape letter to byte value. ``scan_string`` keeps the backslash in the
#: token text so the assembler can re-interpret the escape, while
#: ``scan_char`` folds the escape into a value here.
ESCAPE_TABLE: Dict[str, int] = {
    "n": 10,
    "t": 9,
    "r": 13,
    "0": 0,
    "\\": 92,
    "'": 39,
    '"': 34,
    "a": 7,
    "b": 8,
    "f": 12,
    "v": 11,
}

#: Escapes that only need a backslash in front of them inside assembly text.
INLINE_ESCAPES: FrozenSet[str] = frozenset(["\\", "'", '"'])

#: Largest value a decimal integer literal may carry (``INT_MAX``).
MAX_INT_LITERAL: int = 2147483647


class Token:
    """One lexical token together with its source position.

    Attributes:
        kind: Token class, one of ``keyword``, ``ident``, ``number``, ``char``,
            ``string``, ``op`` or ``eof``.
        value: Token payload: the identifier text, the operator text, the
            decoded integer or character value, or the raw string body.
        line: 1-based line where the token starts.
        column: 1-based column where the token starts.
    """

    __slots__ = ("kind", "value", "line", "column")

    kind: str
    value: Union[str, int]
    line: int
    column: int

    def __init__(self, kind: str, value: Union[str, int], line: int, column: int) -> None:
        """Initialize the token.

        Args:
            kind: Token class as listed in the class docstring.
            value: Token payload.
            line: 1-based line where the token starts.
            column: 1-based column where the token starts.
        """
        self.kind = kind
        self.value = value
        self.line = line
        self.column = column

    def __repr__(self) -> str:
        """Return a debug representation including the source position.

        Returns:
            Text of the form ``Token('ident', 'x', 1, 5)``.
        """
        return "Token(%r, %r, %d, %d)" % (self.kind, self.value, self.line, self.column)

    def describe(self) -> str:
        """Describe the token the way diagnostics refer to it.

        Returns:
            A short human readable phrase such as ``integer 42`` or ``'('``,
            used in "expected ... but found ..." messages.
        """
        if self.kind in ("ident", "keyword", "string"):
            return "%s '%s'" % (self.kind, self.value)
        if self.kind == "number":
            return "integer %d" % self.value
        if self.kind == "char":
            return "character constant %d" % self.value
        if self.kind == "eof":
            return "end of file"
        return "'%s'" % self.value


class Lexer:
    """Turn Z-Lang source text into a list of :class:`Token` objects.

    Attributes:
        source: Source text being scanned.
        path: File name used in diagnostics; may be empty.
        length: Cached ``len(source)``.
        index: Offset of the next character to consume.
        line: 1-based line of ``index``.
        column: 1-based column of ``index``.
        tokens: Tokens produced so far.
    """

    source: str
    path: str
    length: int
    index: int
    line: int
    column: int
    tokens: List[Token]

    def __init__(self, source: str, path: str = "") -> None:
        """Initialize the scanner.

        Args:
            source: Complete source text of one translation unit.
            path: File name reported by diagnostics; empty for anonymous input.
        """
        self.source = source
        self.path = path
        self.length = len(source)
        self.index = 0
        self.line = 1
        self.column = 1
        self.tokens = []

    def error(self, message: str) -> NoReturn:
        """Abort scanning with a diagnostic at the current position.

        Args:
            message: Description of the lexical problem.

        Raises:
            ZLangError: Always; the return annotation is ``NoReturn`` so callers
                type check as if the statement completed normally.
        """
        raise ZLangError(message, self.line, self.column, self.path)

    def peek(self, offset: int = 0) -> str:
        """Look at a character without consuming it.

        Args:
            offset: How far ahead of :attr:`index` to look.

        Returns:
            The character at that offset, or an empty string when the offset
            falls outside the source.
        """
        position = self.index + offset
        if position < 0 or position >= self.length:
            return ""
        return self.source[position]

    def advance(self) -> str:
        """Consume one character and maintain the line and column counters.

        Returns:
            The consumed character, or an empty string at end of input.
        """
        if self.index >= self.length:
            return ""
        character = self.source[self.index]
        self.index += 1
        if character == "\n":
            self.line += 1
            self.column = 1
        else:
            self.column += 1
        return character

    def skip_whitespace(self) -> None:
        """Consume spaces, tabs, carriage returns, newlines and form feeds."""
        while self.index < self.length:
            character = self.source[self.index]
            if character in " \t\r\n\f\v":
                self.advance()
                continue
            break

    def scan(self) -> List[Token]:
        """Scan the whole source.

        Returns:
            Every token in source order, terminated by a single ``eof`` token.
        """
        while True:
            self.skip_whitespace()
            if self.index >= self.length:
                break
            start_line = self.line
            start_column = self.column
            character = self.peek()
            if character.isdigit():
                self.tokens.append(self.scan_number(start_line, start_column))
            elif character.isalpha() or character == "_":
                self.tokens.append(self.scan_ident(start_line, start_column))
            elif character == '"':
                self.tokens.append(self.scan_string(start_line, start_column))
            elif character == "'":
                self.tokens.append(self.scan_char(start_line, start_column))
            else:
                self.tokens.append(self.scan_operator(start_line, start_column))
        self.tokens.append(Token("eof", "", self.line, self.column))
        return self.tokens

    def scan_number(self, line: int, column: int) -> Token:
        """Scan a decimal integer literal.

        Args:
            line: 1-based line where the literal starts.
            column: 1-based column where the literal starts.

        Returns:
            A ``number`` token holding the decoded value.

        Raises:
            ZLangError: If the literal exceeds :data:`MAX_INT_LITERAL`.
        """
        digits = []
        while self.index < self.length and self.source[self.index].isdigit():
            digits.append(self.advance())
        text = "".join(digits)
        value = int(text)
        if value > MAX_INT_LITERAL:
            raise ZLangError("integer literal out of range: " + text, line, column, self.path)
        return Token("number", value, line, column)

    def scan_ident(self, line: int, column: int) -> Token:
        """Scan an identifier or keyword.

        Args:
            line: 1-based line where the word starts.
            column: 1-based column where the word starts.

        Returns:
            A ``keyword`` token when the word is reserved, otherwise an
            ``ident`` token.
        """
        characters = []
        while self.index < self.length:
            character = self.source[self.index]
            if character.isalnum() or character == "_":
                characters.append(self.advance())
            else:
                break
        text = "".join(characters)
        if text in KEYWORDS:
            return Token("keyword", text, line, column)
        return Token("ident", text, line, column)

    def scan_string(self, line: int, column: int) -> Token:
        """Scan a double quoted string literal.

        Escape sequences are kept verbatim, backslash included, because the
        assembler later interprets them again when the literal is emitted with
        ``.asciz``.

        Args:
            line: 1-based line where the literal starts.
            column: 1-based column where the literal starts.

        Returns:
            A ``string`` token whose value is the body without the quotes.

        Raises:
            ZLangError: If the literal is unterminated, spans a newline, or
                contains an escape letter missing from :data:`ESCAPE_TABLE`.
        """
        self.advance()
        characters = []
        while True:
            if self.index >= self.length:
                raise ZLangError("unterminated string literal", line, column, self.path)
            character = self.peek()
            if character == "\n":
                raise ZLangError("newline inside string literal", self.line, self.column, self.path)
            if character == '"':
                self.advance()
                break
            if character == "\\":
                characters.append(self.advance())
                if self.index >= self.length:
                    raise ZLangError("unterminated escape sequence", self.line, self.column, self.path)
                escaped = self.advance()
                if escaped not in ESCAPE_TABLE:
                    raise ZLangError("unknown escape sequence '\\" + escaped + "'",
                                     self.line, self.column - 1, self.path)
                characters.append(escaped)
                continue
            characters.append(self.advance())
        return Token("string", "".join(characters), line, column)

    def scan_char(self, line: int, column: int) -> Token:
        """Scan a single quoted character constant.

        Args:
            line: 1-based line where the constant starts.
            column: 1-based column where the constant starts.

        Returns:
            A ``char`` token holding the decoded byte value.

        Raises:
            ZLangError: If the constant is empty, unterminated, spans a newline,
                uses an unknown escape, or holds a code point above 255.
        """
        self.advance()
        if self.index >= self.length:
            raise ZLangError("unterminated character constant", line, column, self.path)
        first = self.advance()
        if first == "\n":
            raise ZLangError("newline inside character constant", line, column, self.path)
        value = 0
        if first == "\\":
            if self.index >= self.length:
                raise ZLangError("unterminated escape sequence", line, column, self.path)
            escaped = self.advance()
            if escaped not in ESCAPE_TABLE:
                raise ZLangError("unknown escape sequence '\\" + escaped + "'", self.line,
                                 self.column - 1, self.path)
            value = ESCAPE_TABLE[escaped]
        else:
            value = ord(first)
            if value > 255:
                raise ZLangError("character constant out of range", line, column, self.path)
        if self.index >= self.length or self.peek() != "'":
            raise ZLangError("unterminated character constant", line, column, self.path)
        self.advance()
        return Token("char", value, line, column)

    def scan_operator(self, line: int, column: int) -> Token:
        """Scan an operator or separator.

        Args:
            line: 1-based line where the operator starts.
            column: 1-based column where the operator starts.

        Returns:
            An ``op`` token holding the operator text.

        Raises:
            ZLangError: For comment introducers, the bitwise ``&`` and ``|``,
                or any character outside the operator tables.
        """
        pair = self.source[self.index:self.index + 2]
        if pair in TWO_CHAR_OPERATORS:
            self.advance()
            self.advance()
            return Token("op", pair, line, column)
        character = self.advance()
        if character == "/" and self.peek() in ("/", "*"):
            raise ZLangError("Z-Lang has no comment syntax", line, column, self.path)
        if character in ONE_CHAR_OPERATORS:
            return Token("op", character, line, column)
        if character == "&":
            raise ZLangError("bitwise '&' is not part of Z-Lang; use '&&'", line, column, self.path)
        if character == "|":
            raise ZLangError("bitwise '|' is not part of Z-Lang; use '||'", line, column, self.path)
        raise ZLangError("unexpected character '%s'" % character, line, column, self.path)


def tokenize(source: str, path: str = "") -> List[Token]:
    """Tokenize one translation unit.

    Args:
        source: Complete source text.
        path: File name reported by diagnostics; empty for anonymous input.

    Returns:
        Every token in source order, terminated by an ``eof`` token.

    Raises:
        ZLangError: On any lexical error.
    """
    return Lexer(source, path).scan()
