"""Recursive-descent parser for Z-Lang."""

from .errors import ZLangError
from .lexer import tokenize
from . import ast

BUILTINS = frozenset(["print", "putc", "getc", "exit"])

TYPE_KEYWORDS = frozenset(["int", "byte"])

MAX_PARAMS = 8

DEPTH_LIMIT = 128

COMPARISON_OPERATORS = frozenset(["==", "!=", "<", "<=", ">", ">="])


class Parser:
    def __init__(self, tokens, path=""):
        self.tokens = tokens
        self.path = path
        self.position = 0
        self.strings = []
        self.functions = []
        self.globals = []
        self.global_names = {}
        self.function_names = {}
        self.depth = 0

    def enter(self):
        """Bound the recursion depth of the descent.

        The bootstrap compiler gives every function a 1024 byte frame, so an
        unbounded descent is a stack overflow, not a diagnostic.  Both stages
        use the same limit, so both reject the same pathological input.
        """
        self.depth += 1
        if self.depth > DEPTH_LIMIT:
            self.error("code is nested more than %d levels deep" % DEPTH_LIMIT)

    def leave(self):
        self.depth -= 1

    def current(self):
        return self.tokens[self.position]

    def peek(self, offset=1):
        position = self.position + offset
        if position >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[position]

    def advance(self):
        token = self.tokens[self.position]
        if token.kind != "eof":
            self.position += 1
        return token

    def at(self, value):
        token = self.current()
        return token.value == value and token.kind in ("op", "keyword")

    def at_op(self, value):
        token = self.current()
        return token.kind == "op" and token.value == value

    def at_keyword(self, value):
        token = self.current()
        return token.kind == "keyword" and token.value == value

    def error(self, message, token=None):
        target = token if token is not None else self.current()
        raise ZLangError(message, target.line, target.column, self.path)

    def accept(self, value):
        if self.at(value):
            return self.advance()
        return None

    def accept_op(self, value):
        if self.at_op(value):
            return self.advance()
        return None

    def expect(self, value, context=""):
        token = self.current()
        if self.at(value):
            return self.advance()
        detail = " " + context if context else ""
        self.error("expected '%s'%s but found %s" % (value, detail, token.describe()), token)

    def expect_ident(self, context=""):
        token = self.current()
        if token.kind != "ident":
            detail = " " + context if context else ""
            self.error("expected identifier%s but found %s" % (detail, token.describe()), token)
        return self.advance()

    def expect_type(self):
        token = self.current()
        if token.kind == "keyword" and token.value in TYPE_KEYWORDS:
            return self.advance()
        self.error("expected 'int' or 'byte' but found %s" % token.describe(), token)

    def expect_end_statement(self):
        token = self.current()
        if self.at_op(";"):
            self.advance()
            return
        self.error("expected ';' but found %s" % token.describe(), token)

    def parse_program(self):
        while self.current().kind != "eof":
            self.parse_top_level()
        program = ast.Program(self.globals, self.functions, self.strings)
        for declaration in self.globals:
            program.globals_by_name[declaration.name] = declaration
        return program

    def parse_top_level(self):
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
            if count > 2097152:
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

    def expect_op_token(self, value):
        token = self.current()
        if self.at_op(value):
            return self.advance()
        self.error("expected '%s' but found %s" % (value, token.describe()), token)

    def parse_constant(self):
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
        if value < -2147483648 or value > 2147483647:
            self.error("constant initializer out of range", token)
        return value

    def parse_function(self, name, is_byte, name_token):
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

    def parse_block(self):
        token = self.current()
        self.enter()
        if not self.at_op("{"):
            self.error("expected '{' but found %s" % token.describe(), token)
        self.advance()
        statements = []
        while not self.at_op("}"):
            if self.current().kind == "eof":
                self.error("unterminated block", token)
            statements.append(self.parse_statement())
        self.advance()
        self.leave()
        return ast.Block(statements, token.line, token.column)

    def parse_statement(self):
        self.enter()
        node = self.parse_statement_body()
        self.leave()
        return node

    def parse_statement_body(self):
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

    def parse_declaration(self):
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

    def parse_if(self):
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

    def parse_while(self):
        token = self.advance()
        self.expect_op_token("(")
        condition = self.parse_expression()
        self.expect_op_token(")")
        body = self.parse_statement()
        return ast.While(condition, body, token.line, token.column)

    def parse_return(self):
        token = self.advance()
        if self.at_op(";"):
            self.advance()
            return ast.Return(None, token.line, token.column)
        value = self.parse_expression()
        self.expect_end_statement()
        return ast.Return(value, token.line, token.column)

    def parse_expression(self):
        self.enter()
        node = self.parse_or()
        self.leave()
        return node

    def parse_or(self):
        left = self.parse_and()
        while self.at_op("||"):
            token = self.advance()
            right = self.parse_and()
            left = ast.Binary("||", left, right, token.line, token.column)
        return left

    def parse_and(self):
        left = self.parse_equality()
        while self.at_op("&&"):
            token = self.advance()
            right = self.parse_equality()
            left = ast.Binary("&&", left, right, token.line, token.column)
        return left

    def parse_equality(self):
        left = self.parse_relational()
        while self.at_op("==") or self.at_op("!="):
            token = self.advance()
            right = self.parse_relational()
            left = ast.Binary(token.value, left, right, token.line, token.column)
        return left

    def parse_relational(self):
        left = self.parse_additive()
        while self.current().kind == "op" and self.current().value in ("<", "<=", ">", ">="):
            token = self.advance()
            right = self.parse_additive()
            left = ast.Binary(token.value, left, right, token.line, token.column)
        return left

    def parse_additive(self):
        left = self.parse_multiplicative()
        while self.at_op("+") or self.at_op("-"):
            token = self.advance()
            right = self.parse_multiplicative()
            left = ast.Binary(token.value, left, right, token.line, token.column)
        return left

    def parse_multiplicative(self):
        left = self.parse_unary()
        while self.at_op("*") or self.at_op("/") or self.at_op("%"):
            token = self.advance()
            right = self.parse_unary()
            left = ast.Binary(token.value, left, right, token.line, token.column)
        return left

    def parse_unary(self):
        token = self.current()
        if token.kind == "op" and (token.value == "-" or token.value == "!"):
            self.advance()
            operand = self.parse_unary()
            return ast.Unary(token.value, operand, token.line, token.column)
        return self.parse_postfix()

    def parse_postfix(self):
        expression = self.parse_primary()
        while self.at_op("["):
            token = self.advance()
            index = self.parse_expression()
            self.expect_op_token("]")
            expression = ast.Index(expression, index, token.line, token.column)
        return expression

    def parse_arguments(self):
        arguments = []
        if self.at_op(")"):
            return arguments
        while True:
            arguments.append(self.parse_expression())
            if self.accept_op(","):
                continue
            break
        return arguments

    def parse_primary(self):
        token = self.current()
        if token.kind == "number":
            self.advance()
            return ast.Number(token.value, token.line, token.column)
        if token.kind == "char":
            self.advance()
            return ast.Number(token.value, token.line, token.column)
        if token.kind == "string":
            self.advance()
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


def parse(source, path=""):
    tokens = tokenize(source, path)
    parser = Parser(tokens, path)
    return parser.parse_program()
