"""Semantic resolution for Z-Lang.

Resolves identifiers against parameters, locals and globals, allocates one
stack slot per live local quantity and records the signature of every call so
the code generator can decide between word and byte accesses.

Slot allocation is scope aware: leaving a block rewinds the slot counter, so
sibling blocks reuse the same frame slots and only the deepest nesting path has
to fit below :data:`LOCAL_SLOT_LIMIT`.
"""

from __future__ import annotations

from typing import Dict, List, NoReturn, Optional

from .errors import ZLangError
from . import ast

#: Largest number of simultaneously live frame slots a function may use. The
#: generated frame takes four bytes per slot plus the saved ``ra`` and ``s0``.
LOCAL_SLOT_LIMIT = 200

#: Kind tag for a name that resolves to a global.
SYMBOL_GLOBAL = 1

#: Kind tag for a name that resolves to a function parameter.
SYMBOL_PARAM = 2

#: Kind tag for a name that resolves to a local variable.
SYMBOL_LOCAL = 3


class Symbol:
    """A resolved name.

    Attributes:
        name: The name as written in the source.
        kind: One of :data:`SYMBOL_GLOBAL`, :data:`SYMBOL_PARAM` or
            :data:`SYMBOL_LOCAL`.
        slot: Frame slot index; always ``0`` for globals, which are not framed.
        is_byte: ``True`` when the symbol is declared ``byte``, which selects
            byte loads, byte stores and string style ``print`` output.
    """

    __slots__ = ("name", "kind", "slot", "is_byte")

    name: str
    kind: int
    slot: int
    is_byte: bool

    def __init__(self, name: str, kind: int, slot: int, is_byte: bool) -> None:
        """Initialize the symbol.

        Args:
            name: The name as written in the source.
            kind: One of the ``SYMBOL_*`` tags.
            slot: Frame slot index, ``0`` for globals.
            is_byte: ``True`` when the declaration uses the ``byte`` type.
        """
        self.name = name
        self.kind = kind
        self.slot = slot
        self.is_byte = is_byte


class Resolver:
    """Bind names and allocate frame slots for one program.

    Attributes:
        program: Program being resolved.
        path: File name used in diagnostics; may be empty.
        functions: ``name -> Function`` index over the program.
        scope: Active symbols, innermost last.
        block_starts: Index into :attr:`scope` where each open block starts, used
            to detect duplicate declarations in the same block.
        slot_count: Number of frame slots live on the current nesting path.
        current: Function being resolved, or ``None`` between functions.
    """

    program: ast.Program
    path: str
    functions: Dict[str, ast.Function]
    scope: List[Symbol]
    block_starts: List[int]
    slot_count: int
    current: Optional[ast.Function]

    def __init__(self, program: ast.Program, path: str = "") -> None:
        """Initialize the resolver.

        Args:
            program: The parsed program to resolve.
            path: File name reported by diagnostics; empty for anonymous input.
        """
        self.program = program
        self.path = path
        self.functions = {}
        self.scope = []
        self.block_starts = []
        self.slot_count = 0
        self.current = None
        for function in program.functions:
            self.functions[function.name] = function

    def error(self, message: str, node: ast.Node) -> NoReturn:
        """Abort resolution with a diagnostic pointing at a node.

        Args:
            message: Description of the semantic problem.
            node: Node whose position is reported.

        Raises:
            ZLangError: Always.
        """
        raise ZLangError(message, getattr(node, "line", 0), getattr(node, "column", 0),
                         self.path)

    def run(self) -> ast.Program:
        """Resolve every function in the program.

        Returns:
            The same program instance, with symbols and slots filled in.
        """
        for function in self.program.functions:
            self.resolve_function(function)
        return self.program

    def resolve_function(self, function: ast.Function) -> None:
        """Resolve one function body.

        Parameters occupy the first slots of the frame, followed by the locals
        declared along the current nesting path.

        Args:
            function: Function definition to resolve.
        """
        self.current = function
        self.slot_count = 0
        self.scope = []
        self.block_starts = []
        for param in function.params:
            symbol = Symbol(param.name, SYMBOL_PARAM, self.new_slot(function, param), param.is_byte)
            self.scope.append(symbol)
        self.resolve_block(function.body)
        self.current = None

    def new_slot(self, function: ast.Function, node: ast.Node) -> int:
        """Allocate the next frame slot of a function.

        Args:
            function: Function owning the frame.
            node: Node blamed when the limit is exceeded.

        Returns:
            The allocated slot index.

        Raises:
            ZLangError: When the function needs more than
                :data:`LOCAL_SLOT_LIMIT` slots.
        """
        slot = self.slot_count
        self.slot_count += 1
        if self.slot_count > LOCAL_SLOT_LIMIT:
            self.error("function '%s' needs more than %d local slots; split it up"
                       % (function.name, LOCAL_SLOT_LIMIT), node)
        return slot

    def lookup(self, name: str) -> Optional[Symbol]:
        """Resolve a name against the scope stack and then the globals.

        Args:
            name: Name to resolve.

        Returns:
            The matching symbol, or ``None`` when the name is undeclared. A
            global lookup allocates a fresh symbol object each time, which is
            cheap and keeps :class:`Symbol` immutable in practice.
        """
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

    def declare(self, node: ast.VarDecl) -> Symbol:
        """Declare a local variable in the innermost block.

        Args:
            node: Declaration to bind; its ``slot`` field is updated.

        Returns:
            The new symbol.

        Raises:
            ZLangError: On a duplicate name in the same block. Shadowing an
                outer block is allowed.
        """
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

    def resolve_block(self, block: ast.Block) -> None:
        """Resolve a block in a fresh scope.

        Leaving the block drops its symbols and rewinds the slot counter so
        sibling blocks reuse the same frame slots.

        Args:
            block: Block to resolve.
        """
        start = len(self.scope)
        saved_slots = self.slot_count
        self.block_starts.append(start)
        for statement in block.statements:
            self.resolve_statement(statement)
        self.block_starts.pop()
        del self.scope[start:]
        self.slot_count = saved_slots

    def resolve_nested(self, node: Optional[ast.Node]) -> None:
        """Resolve a statement that may or may not be a block.

        Args:
            node: Statement to resolve, or ``None`` for an absent branch.
        """
        if node is None:
            return
        if isinstance(node, ast.Block):
            self.resolve_block(node)
            return
        self.resolve_statement(node)

    def resolve_statement(self, node: ast.Node) -> None:
        """Resolve one statement.

        Args:
            node: Statement to resolve.

        Raises:
            ZLangError: On an unsupported node type, which would indicate a
                parser bug.
        """
        if isinstance(node, ast.Block):
            self.resolve_block(node)
            return
        if isinstance(node, ast.VarDecl):
            # The initializer is resolved before the name is declared, so
            # ``int x = x;`` cannot refer to the variable being declared.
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

    def resolve_lvalue(self, node: ast.Node) -> None:
        """Resolve the target of an assignment.

        Args:
            node: Assignment target, either an identifier or a subscript.

        Raises:
            ZLangError: When the name is undeclared, the target is an array, or
                the node cannot be assigned to.
        """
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
            self.resolve_expression(node.index)
            return
        self.error("invalid assignment target", node)

    def resolve_expression(self, node: ast.Node) -> None:
        """Resolve one expression, annotating identifiers and calls.

        Args:
            node: Expression to resolve.

        Raises:
            ZLangError: When a name is undeclared, a callee is unknown, the
                argument count mismatches, or the node type is unsupported.
        """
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


def resolve(program: ast.Program, path: str = "") -> ast.Program:
    """Resolve a parsed program.

    Args:
        program: Program produced by :func:`zlang.parser.parse`.
        path: File name reported by diagnostics; empty for anonymous input.

    Returns:
        The same program instance, with symbols and frame slots filled in.

    Raises:
        ZLangError: On any semantic error.
    """
    return Resolver(program, path).run()
