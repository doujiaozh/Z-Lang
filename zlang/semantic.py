"""Semantic resolution for Z-Lang.

Resolves identifiers against parameters, locals and globals, allocates one
stack slot per local quantity and records the signature of every call so the
code generator can decide between word and byte accesses.
"""

from .errors import ZLangError
from . import ast

LOCAL_SLOT_LIMIT = 200

EXPRESSION_DEPTH_LIMIT = 128

BLOCK_DEPTH_LIMIT = 40

SYMBOL_GLOBAL = 1
SYMBOL_PARAM = 2
SYMBOL_LOCAL = 3


class Symbol:
    __slots__ = ("name", "kind", "slot", "is_byte")

    def __init__(self, name, kind, slot, is_byte):
        self.name = name
        self.kind = kind
        self.slot = slot
        self.is_byte = is_byte


class Resolver:
    def __init__(self, program, path=""):
        self.program = program
        self.path = path
        self.functions = {}
        self.scope = []
        self.block_starts = []
        self.slot_count = 0
        self.current = None
        self.depth = 0
        for function in program.functions:
            self.functions[function.name] = function

    def error(self, message, node):
        raise ZLangError(message, getattr(node, "line", 0), getattr(node, "column", 0),
                         self.path)

    def run(self):
        for function in self.program.functions:
            self.resolve_function(function)
        return self.program

    def resolve_function(self, function):
        self.current = function
        self.slot_count = 0
        self.scope = []
        self.block_starts = []
        for param in function.params:
            symbol = Symbol(param.name, SYMBOL_PARAM, self.new_slot(function, param), param.is_byte)
            self.scope.append(symbol)
        self.resolve_block(function.body)
        self.current = None

    def new_slot(self, function, node):
        slot = self.slot_count
        self.slot_count += 1
        if self.slot_count > LOCAL_SLOT_LIMIT:
            self.error("function '%s' needs more than %d local slots; split it up"
                       % (function.name, LOCAL_SLOT_LIMIT), node)
        return slot

    def lookup(self, name):
        index = len(self.scope) - 1
        while index >= 0:
            symbol = self.scope[index]
            if symbol.name == name:
                return symbol
            index -= 1
        declaration = self.program.globals_by_name.get(name)
        if declaration is not None:
            return Symbol(name, SYMBOL_GLOBAL, 0, declaration.is_byte)
        return None

    def declare(self, node):
        start = self.block_starts[-1] if self.block_starts else 0
        index = start
        while index < len(self.scope):
            if self.scope[index].name == node.name:
                self.error("duplicate local '%s'" % node.name, node)
            index += 1
        symbol = Symbol(node.name, SYMBOL_LOCAL, self.new_slot(self.current, node), node.is_byte)
        node.slot = symbol.slot
        self.scope.append(symbol)
        return symbol

    def resolve_block(self, block):
        start = len(self.scope)
        saved_slots = self.slot_count
        if len(self.block_starts) >= BLOCK_DEPTH_LIMIT:
            self.error("blocks are nested more than %d deep" % BLOCK_DEPTH_LIMIT, block)
        self.block_starts.append(start)
        for statement in block.statements:
            self.resolve_statement(statement)
        self.block_starts.pop()
        del self.scope[start:]
        self.slot_count = saved_slots

    def resolve_nested(self, node):
        if node is None:
            return
        if isinstance(node, ast.Block):
            self.resolve_block(node)
            return
        self.resolve_statement(node)

    def resolve_statement(self, node):
        if isinstance(node, ast.Block):
            self.resolve_block(node)
            return
        if isinstance(node, ast.VarDecl):
            if node.initializer is not None:
                self.resolve_expression(node.initializer)
            self.declare(node)
            return
        if isinstance(node, ast.If):
            self.resolve_expression(node.condition)
            self.resolve_nested(node.then_branch)
            if node.else_branch is not None:
                self.resolve_nested(node.else_branch)
            return
        if isinstance(node, ast.While):
            self.resolve_expression(node.condition)
            self.resolve_nested(node.body)
            return
        if isinstance(node, ast.Return):
            if node.value is not None:
                self.resolve_expression(node.value)
            return
        if isinstance(node, (ast.Break, ast.Continue)):
            return
        if isinstance(node, ast.Assign):
            self.resolve_lvalue(node.target)
            self.resolve_expression(node.value)
            return
        if isinstance(node, ast.ExprStmt):
            self.resolve_expression(node.expression)
            return
        self.error("unsupported statement %s" % type(node).__name__, node)

    def resolve_lvalue(self, node):
        if isinstance(node, ast.Identifier):
            symbol = self.lookup(node.name)
            if symbol is None:
                self.error("use of undeclared name '%s'" % node.name, node)
            if symbol.kind == SYMBOL_GLOBAL:
                declaration = self.program.globals_by_name[node.name]
                if declaration.element_count > 0:
                    self.error("cannot assign to array '%s'" % node.name, node)
            node.symbol = symbol
            return
        if isinstance(node, ast.Index):
            self.resolve_expression(node.base)
            self.check_subscript(node)
            self.resolve_expression(node.index)
            return
        self.error("invalid assignment target", node)

    def check_subscript(self, node):
        """A subscript needs an address, not a value.

        The base of ``a[i]`` must therefore be a string literal, a global array,
        or a ``byte`` scalar -- ``byte`` is the language's byte pointer.  An
        ``int`` scalar has no address in the value model, and scaling it as if it
        were an array base is a miscompile, so it is rejected here.
        """
        base = node.base
        if isinstance(base, ast.StringLiteral):
            return
        if isinstance(base, ast.Identifier):
            symbol = base.symbol
            if symbol.kind == SYMBOL_GLOBAL:
                declaration = self.program.globals_by_name[base.name]
                if declaration.element_count > 0 or declaration.is_byte:
                    return
                self.error("'%s' is an int scalar, it has no elements" % base.name, node)
            if symbol.is_byte:
                return
            self.error("'%s' is an int scalar, it has no elements" % base.name, node)
        self.error("a subscript needs a name or a string literal", node)

    def resolve_expression(self, node):
        self.depth += 1
        if self.depth > EXPRESSION_DEPTH_LIMIT:
            self.error("expression is nested more than %d levels deep"
                       % EXPRESSION_DEPTH_LIMIT, node)
        self.dispatch_expression(node)
        self.depth -= 1

    def dispatch_expression(self, node):
        if isinstance(node, (ast.Number, ast.StringLiteral)):
            return
        if isinstance(node, ast.Identifier):
            symbol = self.lookup(node.name)
            if symbol is None:
                self.error("use of undeclared name '%s'" % node.name, node)
            node.symbol = symbol
            return
        if isinstance(node, ast.Index):
            self.resolve_expression(node.base)
            self.check_subscript(node)
            self.resolve_expression(node.index)
            return
        if isinstance(node, ast.Call):
            function = self.functions.get(node.name)
            if function is None:
                self.error("call to undefined function '%s'" % node.name, node)
            if len(node.arguments) != len(function.params):
                self.error("function '%s' expects %d argument(s) but %d given"
                           % (node.name, len(function.params), len(node.arguments)), node)
            node.signature = function
            for argument in node.arguments:
                self.resolve_expression(argument)
            return
        if isinstance(node, ast.Print):
            for argument in node.arguments:
                self.resolve_expression(argument)
            return
        if isinstance(node, ast.Putc):
            self.resolve_expression(node.value)
            return
        if isinstance(node, ast.Getc):
            return
        if isinstance(node, ast.Exit):
            self.resolve_expression(node.value)
            return
        if isinstance(node, ast.Unary):
            self.resolve_expression(node.operand)
            return
        if isinstance(node, ast.Binary):
            self.resolve_expression(node.left)
            self.resolve_expression(node.right)
            return
        self.error("unsupported expression %s" % type(node).__name__, node)


def resolve(program, path=""):
    return Resolver(program, path).run()
