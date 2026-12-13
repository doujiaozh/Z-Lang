"""Tokenizer for Z-Lang.

Comments are lexical noise, not grammar: ``//`` runs to the end of the line and
``/* */`` runs to the first ``*/`` (no nesting).  Both are discarded here, so
they can never reach the parser, the syntax tree or the code generator.  That
is the whole point: the bootstrap compiler has to reproduce the stage one output
byte for byte, and trivia cannot influence it if it never leaves the scanner.
"""

from .errors import ZLangError

KEYWORDS = frozenset(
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

TWO_CHAR_OPERATORS = (
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
)

ONE_CHAR_OPERATORS = frozenset("(){}[];,=+-*/%!<>")

ESCAPE_TABLE = {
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

INLINE_ESCAPES = frozenset(["\\", "'", '"'])

MAX_INT_LITERAL = 2147483647


class Token:
    __slots__ = ("kind", "value", "line", "column")

    def __init__(self, kind, value, line, column):
        self.kind = kind
        self.value = value
        self.line = line
        self.column = column

    def __repr__(self):
        return "Token(%r, %r, %d, %d)" % (self.kind, self.value, self.line, self.column)

    def describe(self):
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
    def __init__(self, source, path=""):
        self.source = source
        self.path = path
        self.length = len(source)
        self.index = 0
        self.line = 1
        self.column = 1
        self.tokens = []

    def error(self, message):
        raise ZLangError(message, self.line, self.column, self.path)

    def peek(self, offset=0):
        position = self.index + offset
        if position < 0 or position >= self.length:
            return ""
        return self.source[position]

    def advance(self):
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

    def skip_trivia(self):
        """Consume whitespace and comments; they produce no token at all.

        Line and column counters keep running inside comments so that the
        diagnostics of every later token still point at the real source line.
        """
        while self.index < self.length:
            character = self.source[self.index]
            if character in " \t\r\n\f\v":
                self.advance()
                continue
            if character == "/" and self.peek(1) == "/":
                while self.index < self.length and self.source[self.index] != "\n":
                    self.advance()
                continue
            if character == "/" and self.peek(1) == "*":
                start_line = self.line
                start_column = self.column
                self.advance()
                self.advance()
                while True:
                    if self.index >= self.length:
                        raise ZLangError("unterminated block comment", start_line,
                                         start_column, self.path)
                    if self.peek() == "*" and self.peek(1) == "/":
                        self.advance()
                        self.advance()
                        break
                    self.advance()
                continue
            break

    def scan(self):
        while True:
            self.skip_trivia()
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

    def scan_number(self, line, column):
        digits = []
        while self.index < self.length and self.source[self.index].isdigit():
            digits.append(self.advance())
        text = "".join(digits)
        value = int(text)
        if value > MAX_INT_LITERAL:
            raise ZLangError("integer literal out of range: " + text, line, column, self.path)
        return Token("number", value, line, column)

    def scan_ident(self, line, column):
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

    def scan_string(self, line, column):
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

    def scan_char(self, line, column):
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

    def scan_operator(self, line, column):
        pair = self.source[self.index:self.index + 2]
        if pair in TWO_CHAR_OPERATORS:
            self.advance()
            self.advance()
            return Token("op", pair, line, column)
        character = self.advance()
        if character in ONE_CHAR_OPERATORS:
            return Token("op", character, line, column)
        if character == "&":
            raise ZLangError("bitwise '&' is not part of Z-Lang; use '&&'", line, column, self.path)
        if character == "|":
            raise ZLangError("bitwise '|' is not part of Z-Lang; use '||'", line, column, self.path)
        raise ZLangError("unexpected character '%s'" % character, line, column, self.path)


def tokenize(source, path=""):
    return Lexer(source, path).scan()
