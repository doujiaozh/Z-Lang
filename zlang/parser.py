"""Recursive-descent parser for Z-Lang.

The grammar is designed so that every construct can be recognised with a
bounded amount of lookahead: the parser only ever needs the current token plus
one token of context, which keeps the bootstrap implementation small. String
literals are collected while parsing so code generation can emit them as a
contiguous ``.rodata`` block.
"""

from __future__ import annotations

from typing import Dict, List, NoReturn, Optional, Tuple

from .errors import ZLangError
from .lexer import Token, tokenize
from . import ast

#: Names the language predefines. They may be called but never redefined, and
#: they may not be used as local names either.
BUILTINS = frozenset(["print", "putc", "getc", "exit"])

#: Keywords that introduce a declarator.
TYPE_KEYWORDS = frozenset(["int", "byte"])

#: Upper bound on declared parameters; it matches the eight argument registers
#: ``a0`` to ``a7`` used by the calling convention.
MAX_PARAMS = 8

#: Relational operators, listed here to document the precedence level handled
#: by :meth:`Parser.parse_relational`.
COMPARISON_OPERATORS = frozenset(["==", "!=", "<", "<=", ">", ">="])

#: Largest array length accepted in a global declaration (2 Mi elements, which
#: is 8 MiB for an ``int`` array).
MAX_ARRAY_ELEMENTS = 2097152

#: Smallest constant initializer value (``INT_MIN``).
MIN_CONSTANT = -2147483648

#: Largest constant initializer value (``INT_MAX``).
MAX_CONSTANT = 2147483647


class Parser:
    """Turn a token list into an abstract syntax tree.

    Attributes:
        tokens: Token stream, always terminated by an ``eof`` token.
        path: File name used in diagnostics; may be empty.
        position: Index of the current token in :attr:`tokens`.
        strings: ``(label, text)`` pairs of the string literals seen so far, in
            the order they were created.
        functions: Function definitions parsed so far.
        globals: Global declarations parsed so far.
        global_names: ``name -> (is_byte, element_count)`` for declared globals.
        function_names: Names of the functions defined so far, used to reject
            duplicate definitions while still allowing forward calls.
    """

    tokens: List[Token]
    path: str
    position: int
    strings: List[Tuple[str, str]]
    functions: List[ast.Function]
    globals: List[ast.GlobalVar]
    global_names: Dict[str, Tuple[bool, int]]
    function_names: Dict[str, bool]

    def __init__(self, tokens: List[Token], path: str = "") -> None:
        """Initialize the parser.

        Args:
            tokens: Complete token stream for one translation unit.
            path: File name reported by diagnostics; empty for anonymous input.
        """
        self.tokens = tokens
        self.path = path
        self.position = 0
        self.strings = []
        self.functions = []
        self.globals = []
        self.global_names = {}
        self.function_names = {}

    def current(self) -> Token:
        """Return the token under the cursor.

        Returns:
            The current token; it is the ``eof`` token once parsing ran out of
            input.
        """
        return self.tokens[self.position]

    def peek(self, offset: int = 1) -> Token:
        """Return a token ahead of the cursor without consuming it.

        Args:
            offset: How far ahead to look.

        Returns:
            The token at that offset, or the trailing ``eof`` token when the
            offset falls past the end of the stream.
        """
        position = self.position + offset
        if position >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[position]

    def advance(self) -> Token:
        """Consume the current token.

        The trailing ``eof`` token is never consumed, so the cursor always has
        something to point at.

        Returns:
            The token that was current before the call.
        """
        token = self.tokens[self.position]
        if token.kind != "eof":
            self.position += 1
        return token

    def at(self, value: str) -> bool:
        """Test whether the cursor sits on an operator or keyword.

        Args:
            value: Operator or keyword spelling to compare against.

        Returns:
            ``True`` when the current token is an ``op`` or ``keyword`` with
            that spelling.
        """
        token = self.current()
        return token.value == value and token.kind in ("op", "keyword")

    def at_op(self, value: str) -> bool:
        """Test whether the cursor sits on a specific operator.

        Args:
            value: Operator spelling to compare against.

        Returns:
            ``True`` when the current token is that operator.
        """
        token = self.current()
        return token.kind == "op" and token.value == value

    def at_keyword(self, value: str) -> bool:
        """Test whether the cursor sits on a specific keyword.

        Args:
            value: Keyword spelling to compare against.

        Returns:
            ``True`` when the current token is that keyword.
        """
        token = self.current()
        return token.kind == "keyword" and token.value == value

    def error(self, message: str, token: Optional[Token] = None) -> NoReturn:
        """Abort parsing with a diagnostic.

        Args:
            message: Description of the syntax problem.
            token: Token to blame; defaults to the token under the cursor.

        Raises:
            ZLangError: Always.
        """
        target = token if token is not None else self.current()
        raise ZLangError(message, target.line, target.column, self.path)

    def accept(self, value: str) -> Optional[Token]:
        """Consume an operator or keyword when present.

        Args:
            value: Operator or keyword spelling to accept.

        Returns:
            The consumed token, or ``None`` when the cursor sits elsewhere.
        """
        if self.at(value):
            return self.advance()
        return None

    def accept_op(self, value: str) -> Optional[Token]:
        """Consume an operator when present.

        Args:
            value: Operator spelling to accept.

        Returns:
            The consumed token, or ``None`` when the cursor sits elsewhere.
        """
        if self.at_op(value):
            return self.advance()
        return None

    def expect(self, value: str, context: str = "") -> Token:
        """Consume a required operator or keyword.

        Args:
            value: Required spelling.
            context: Extra words inserted into the diagnostic, for example
                ``"after a return type"``.

        Returns:
            The consumed token.

        Raises:
            ZLangError: When the cursor sits on anything else.
        """
        token = self.current()
        if self.at(value):
            return self.advance()
        detail = " " + context if context else ""
        self.error("expected '%s'%s but found %s" % (value, detail, token.describe()), token)

    def expect_ident(self, context: str = "") -> Token:
        """Consume a required identifier.

        Args:
            context: Extra words inserted into the diagnostic.

        Returns:
            The consumed ``ident`` token.

        Raises:
            ZLangError: When the cursor sits on anything but an identifier.
        """
        token = self.current()
        if token.kind != "ident":
            detail = " " + context if context else ""
            self.error("expected identifier%s but found %s" % (detail, token.describe()), token)
        return self.advance()

    def expect_type(self) -> Token:
        """Consume a required ``int`` or ``byte`` type keyword.

        Returns:
            The consumed ``keyword`` token.

        Raises:
            ZLangError: When the cursor sits on anything else.
        """
        token = self.current()
        if token.kind == "keyword" and token.value in TYPE_KEYWORDS:
            return self.advance()
        self.error("expected 'int' or 'byte' but found %s" % token.describe(), token)

    def expect_end_statement(self) -> None:
        """Consume the ``;`` that terminates a statement.

        Raises:
            ZLangError: When the cursor sits on anything but a semicolon.
        """
        token = self.current()
        if self.at_op(";"):
            self.advance()
            return
        self.error("expected ';' but found %s" % token.describe(), token)

    def parse_program(self) -> ast.Program:
        """Parse a whole translation unit.

        Returns:
            The parsed program, with :attr:`ast.Program.globals_by_name` already
            filled in.
        """
        while self.current().kind != "eof":
            self.parse_top_level()
        program = ast.Program(self.globals, self.functions, self.strings)
        for declaration in self.globals:
            program.globals_by_name[declaration.name] = declaration
        return program

    def parse_top_level(self) -> None:
        """Parse one global declaration or function definition.

        The declarator decides which one it is: a ``(`` after the name starts a
        parameter list, a ``[`` starts an array declarator, and anything else is
        a scalar with an optional constant initializer.

        Raises:
            ZLangError: On a duplicate or malformed declaration.
        """
        type_token = self.expect_type()
        is_byte = type_token.value == "byte"
        name_token = self.expect_ident("for a global name")
        name = name_token.value
        if self.at_op("("):
            self.parse_function(name, is_byte, name_token)
            return
        if name in self.global_names:
            self.error("duplicate global '%s'" % name, name_token)
        if name in self.function_names:
            self.error("'%s' already names a function" % name, name_token)
        if self.at_op("["):
            self.advance()
            size_token = self.current()
            if size_token.kind != "number":
                self.error("expected array size but found %s" % size_token.describe(), size_token)
            count = self.advance().value
            if count <= 0:
                self.error("array size must be positive", size_token)
            if count > MAX_ARRAY_ELEMENTS:
                self.error("array size too large", size_token)
            self.expect_op_token("]")
            self.expect_end_statement()
            self.global_names[name] = (is_byte, count)
            self.globals.append(ast.GlobalVar(name, is_byte, count, None, size_token.line,
                                              size_token.column))
            return
        initializer = None
        if self.at_op("="):
            self.advance()
            initializer = self.parse_constant()
        self.expect_end_statement()
        self.global_names[name] = (is_byte, 0)
        self.globals.append(ast.GlobalVar(name, is_byte, 0, initializer, name_token.line,
                                          name_token.column))

    def expect_op_token(self, value: str) -> Token:
        """Consume a required operator.

        Args:
            value: Required operator spelling.

        Returns:
            The consumed ``op`` token.

        Raises:
            ZLangError: When the cursor sits on anything else.
        """
        token = self.current()
        if self.at_op(value):
            return self.advance()
        self.error("expected '%s' but found %s" % (value, token.describe()), token)

    def parse_constant(self) -> int:
        """Parse the constant expression allowed in a global initializer.

        Only an optional leading ``-`` applied to an integer or character
        literal is accepted; there is no constant folding.

        Returns:
            The folded constant value.

        Raises:
            ZLangError: When the token is not a constant or the value is out of
                the 32 bit signed range.
        """
        negative = False
        if self.at_op("-"):
            self.advance()
            negative = True
        token = self.current()
        if token.kind == "number":
            value = self.advance().value
        elif token.kind == "char":
            value = self.advance().value
        else:
            self.error("expected a constant initializer but found %s" % token.describe(), token)
        if negative:
            value = -value
        if value < MIN_CONSTANT or value > MAX_CONSTANT:
            self.error("constant initializer out of range", token)
        return value

    def parse_function(self, name: str, is_byte: bool, name_token: Token) -> None:
        """Parse a function definition once its name has been read.

        Args:
            name: Already consumed function name.
            is_byte: ``True`` when the declared return type is ``byte``.
            name_token: Token holding the function name, used for diagnostics.

        Raises:
            ZLangError: On a redefined builtin, a duplicate definition, too many
                parameters, or duplicate parameter names.
        """
        if name in BUILTINS:
            self.error("'%s' is a builtin and cannot be redefined" % name, name_token)
        if name in self.function_names:
            self.error("duplicate function '%s'" % name, name_token)
        if name in self.global_names:
            self.error("'%s' already names a global" % name, name_token)
        self.expect_op_token("(")
        params = []
        if not self.at_op(")"):
            while True:
                type_token = self.expect_type()
                param_token = self.expect_ident("for a parameter")
                if len(params) >= MAX_PARAMS:
                    self.error("a function may declare at most %d parameters" % MAX_PARAMS,
                               param_token)
                for existing in params:
                    if existing.name == param_token.value:
                        self.error("duplicate parameter '%s'" % param_token.value, param_token)
                params.append(ast.Param(param_token.value, type_token.value == "byte",
                                        param_token.line, param_token.column))
                if self.accept_op(","):
                    continue
                break
        self.expect_op_token(")")
        self.function_names[name] = True
        body = self.parse_block()
        function = ast.Function(name, is_byte, params, body, name_token.line, name_token.column)
        self.functions.append(function)

    def parse_block(self) -> ast.Block:
        """Parse a brace delimited block.

        Returns:
            The parsed block node.

        Raises:
            ZLangError: When the opening brace is missing or the block is not
                terminated before the end of input.
        """
        token = self.current()
        if not self.at_op("{"):
            self.error("expected '{' but found %s" % token.describe(), token)
        self.advance()
        statements = []
        while not self.at_op("}"):
            if self.current().kind == "eof":
                self.error("unterminated block", token)
            statements.append(self.parse_statement())
        self.advance()
        return ast.Block(statements, token.line, token.column)

    def parse_statement(self) -> ast.Node:
        """Parse one statement.

        Returns:
            The parsed statement node. A stray ``;`` becomes an empty block so
            that callers always receive a statement node.

        Raises:
            ZLangError: On a malformed statement or a missing semicolon.
        """
        token = self.current()
        if token.kind == "op" and token.value == ";":
            self.advance()
            return ast.Block([], token.line, token.column)
        if token.kind == "op" and token.value == "{":
            return self.parse_block()
        if token.kind == "keyword" and token.value in TYPE_KEYWORDS:
            return self.parse_declaration()
        if token.kind == "keyword":
            if token.value == "if":
                return self.parse_if()
            if token.value == "while":
                return self.parse_while()
            if token.value == "return":
                return self.parse_return()
            if token.value == "break":
                self.advance()
                self.expect_end_statement()
                return ast.Break(token.line, token.column)
            if token.value == "continue":
                self.advance()
                self.expect_end_statement()
                return ast.Continue(token.line, token.column)
            if token.value in BUILTINS:
                expression = self.parse_expression()
                self.expect_end_statement()
                return ast.ExprStmt(expression, token.line, token.column)
            self.error("unexpected keyword '%s'" % token.value, token)
        # Anything else starts with an expression, which becomes either an
        # assignment or a bare expression statement.
        expression = self.parse_expression()
        if self.at_op("="):
            self.advance()
            if not isinstance(expression, (ast.Identifier, ast.Index)):
                self.error("invalid assignment target", token)
            value = self.parse_expression()
            self.expect_end_statement()
            return ast.Assign(expression, value, token.line, token.column)
        self.expect_end_statement()
        return ast.ExprStmt(expression, token.line, token.column)

    def parse_declaration(self) -> ast.VarDecl:
        """Parse a local variable declaration.

        Returns:
            The parsed declaration node.

        Raises:
            ZLangError: When a builtin name is reused or the semicolon is
                missing.
        """
        type_token = self.expect_type()
        name_token = self.expect_ident("for a local variable")
        if name_token.value in BUILTINS:
            self.error("'%s' is a builtin and cannot be used as a name" % name_token.value,
                       name_token)
        initializer = None
        if self.at_op("="):
            self.advance()
            initializer = self.parse_expression()
        self.expect_end_statement()
        return ast.VarDecl(name_token.value, type_token.value == "byte", initializer,
                           name_token.line, name_token.column)

    def parse_if(self) -> ast.If:
        """Parse an ``if`` statement, including its optional ``else`` branch.

        Returns:
            The parsed conditional node.
        """
        token = self.advance()
        self.expect_op_token("(")
        condition = self.parse_expression()
        self.expect_op_token(")")
        then_branch = self.parse_statement()
        else_branch = None
        if self.at_keyword("else"):
            self.advance()
            else_branch = self.parse_statement()
        return ast.If(condition, then_branch, else_branch, token.line, token.column)

    def parse_while(self) -> ast.While:
        """Parse a ``while`` loop.

        Returns:
            The parsed loop node.
        """
        token = self.advance()
        self.expect_op_token("(")
        condition = self.parse_expression()
        self.expect_op_token(")")
        body = self.parse_statement()
        return ast.While(condition, body, token.line, token.column)

    def parse_return(self) -> ast.Return:
        """Parse a ``return`` statement with an optional value.

        Returns:
            The parsed return node.
        """
        token = self.advance()
        if self.at_op(";"):
            self.advance()
            return ast.Return(None, token.line, token.column)
        value = self.parse_expression()
        self.expect_end_statement()
        return ast.Return(value, token.line, token.column)

    def parse_expression(self) -> ast.Node:
        """Parse an expression, starting at the lowest precedence level.

        Returns:
            The root of the parsed expression.
        """
        return self.parse_or()

    def parse_or(self) -> ast.Node:
        """Parse the left associative ``||`` level.

        Returns:
            The parsed expression.
        """
        left = self.parse_and()
        while self.at_op("||"):
            token = self.advance()
            right = self.parse_and()
            left = ast.Binary("||", left, right, token.line, token.column)
        return left

    def parse_and(self) -> ast.Node:
        """Parse the left associative ``&&`` level.

        Returns:
            The parsed expression.
        """
        left = self.parse_equality()
        while self.at_op("&&"):
            token = self.advance()
            right = self.parse_equality()
            left = ast.Binary("&&", left, right, token.line, token.column)
        return left

    def parse_equality(self) -> ast.Node:
        """Parse the left associative ``==`` and ``!=`` level.

        Returns:
            The parsed expression.
        """
        left = self.parse_relational()
        while self.at_op("==") or self.at_op("!="):
            token = self.advance()
            right = self.parse_relational()
            left = ast.Binary(token.value, left, right, token.line, token.column)
        return left

    def parse_relational(self) -> ast.Node:
        """Parse the left associative relational level.

        Returns:
            The parsed expression.
        """
        left = self.parse_additive()
        while self.current().kind == "op" and self.current().value in ("<", "<=", ">", ">="):
            token = self.advance()
            right = self.parse_additive()
            left = ast.Binary(token.value, left, right, token.line, token.column)
        return left

    def parse_additive(self) -> ast.Node:
        """Parse the left associative ``+`` and ``-`` level.

        Returns:
            The parsed expression.
        """
        left = self.parse_multiplicative()
        while self.at_op("+") or self.at_op("-"):
            token = self.advance()
            right = self.parse_multiplicative()
            left = ast.Binary(token.value, left, right, token.line, token.column)
        return left

    def parse_multiplicative(self) -> ast.Node:
        """Parse the left associative ``*``, ``/`` and ``%`` level.

        Returns:
            The parsed expression.
        """
        left = self.parse_unary()
        while self.at_op("*") or self.at_op("/") or self.at_op("%"):
            token = self.advance()
            right = self.parse_unary()
            left = ast.Binary(token.value, left, right, token.line, token.column)
        return left

    def parse_unary(self) -> ast.Node:
        """Parse a prefix ``-`` or ``!``, which binds right to left.

        Returns:
            The parsed expression.
        """
        token = self.current()
        if token.kind == "op" and (token.value == "-" or token.value == "!"):
            self.advance()
            operand = self.parse_unary()
            return ast.Unary(token.value, operand, token.line, token.column)
        return self.parse_postfix()

    def parse_postfix(self) -> ast.Node:
        """Parse chained subscript operations applied to a primary expression.

        Returns:
            The parsed expression.
        """
        expression = self.parse_primary()
        while self.at_op("["):
            token = self.advance()
            index = self.parse_expression()
            self.expect_op_token("]")
            expression = ast.Index(expression, index, token.line, token.column)
        return expression

    def parse_arguments(self) -> List[ast.Node]:
        """Parse a comma separated argument list.

        The cursor must sit just after the opening parenthesis.

        Returns:
            The argument expressions in call order, possibly empty.
        """
        arguments = []
        if self.at_op(")"):
            return arguments
        while True:
            arguments.append(self.parse_expression())
            if self.accept_op(","):
                continue
            break
        return arguments

    def parse_primary(self) -> ast.Node:
        """Parse a literal, name, parenthesised expression or builtin call.

        Returns:
            The parsed expression.

        Raises:
            ZLangError: On an unexpected token, a bare type keyword, or a
                misused keyword.
        """
        token = self.current()
        if token.kind == "number":
            self.advance()
            return ast.Number(token.value, token.line, token.column)
        if token.kind == "char":
            self.advance()
            return ast.Number(token.value, token.line, token.column)
        if token.kind == "string":
            self.advance()
            # Labels are numbered in creation order, which also fixes the order
            # of the emitted .rodata block.
            label = "__z_str_%d" % len(self.strings)
            self.strings.append((label, token.value))
            return ast.StringLiteral(token.value, label, token.line, token.column)
        if token.kind == "ident":
            self.advance()
            if self.at_op("("):
                self.advance()
                arguments = self.parse_arguments()
                self.expect_op_token(")")
                return ast.Call(token.value, arguments, token.line, token.column)
            return ast.Identifier(token.value, token.line, token.column)
        if token.kind == "op" and token.value == "(":
            self.advance()
            expression = self.parse_expression()
            self.expect_op_token(")")
            return expression
        if token.kind == "keyword":
            if token.value == "print":
                self.advance()
                self.expect_op_token("(")
                arguments = self.parse_arguments()
                self.expect_op_token(")")
                return ast.Print(arguments, token.line, token.column)
            if token.value == "putc":
                self.advance()
                self.expect_op_token("(")
                value = self.parse_expression()
                self.expect_op_token(")")
                return ast.Putc(value, token.line, token.column)
            if token.value == "getc":
                self.advance()
                self.expect_op_token("(")
                self.expect_op_token(")")
                return ast.Getc(token.line, token.column)
            if token.value == "exit":
                self.advance()
                self.expect_op_token("(")
                value = self.parse_expression()
                self.expect_op_token(")")
                return ast.Exit(value, token.line, token.column)
            if token.value in TYPE_KEYWORDS:
                self.error("'%s' is not valid inside an expression" % token.value, token)
        self.error("unexpected %s in expression" % token.describe(), token)


def parse(source: str, path: str = "") -> ast.Program:
    """Tokenize and parse one translation unit.

    Args:
        source: Complete source text.
        path: File name reported by diagnostics; empty for anonymous input.

    Returns:
        The parsed program.

    Raises:
        ZLangError: On any lexical or syntax error.
    """
    tokens = tokenize(source, path)
    parser = Parser(tokens, path)
    return parser.parse_program()
