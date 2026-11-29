"""Abstract syntax tree for Z-Lang.

Every node keeps the source position so diagnostics and the bootstrap
implementation can report precise locations. Nodes carry a few slots that the
resolver fills in later (``Identifier.symbol``, ``VarDecl.slot``,
``Call.signature``); until then those slots hold ``None`` or ``0``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

if TYPE_CHECKING:  # pragma: no cover - import cycle guard for type checkers only
    from .semantic import Symbol


class Node:
    """Base class for every syntax node.

    Attributes:
        line: 1-based line where the construct starts, ``0`` when unknown.
        column: 1-based column where the construct starts, ``0`` when unknown.
    """

    __slots__ = ("line", "column")

    line: int
    column: int

    def __init__(self, line: int = 0, column: int = 0) -> None:
        """Initialize the node.

        Args:
            line: 1-based line where the construct starts.
            column: 1-based column where the construct starts.
        """
        self.line = line
        self.column = column

    def children(self) -> Sequence["Node"]:
        """List the direct child nodes in source order.

        Returns:
            The child nodes; leaf nodes return an empty sequence.
        """
        return ()

    def __repr__(self) -> str:
        """Return the node class name.

        Returns:
            The unqualified class name, which keeps tree dumps readable.
        """
        return type(self).__name__


class Program(Node):
    """A whole translation unit.

    Attributes:
        globals: Global scalar and array declarations in source order.
        functions: Function definitions in source order.
        strings: ``(label, text)`` pairs for every string literal, in the order
            they were created by the parser.
        globals_by_name: Index over :attr:`globals`, filled in by the parser so
            later stages can look a global up by name.
    """

    __slots__ = ("globals", "functions", "strings", "globals_by_name")

    globals: List["GlobalVar"]
    functions: List["Function"]
    strings: List[Tuple[str, str]]
    globals_by_name: Dict[str, "GlobalVar"]

    def __init__(self, globals_: List["GlobalVar"], functions: List["Function"],
                 strings: List[Tuple[str, str]]) -> None:
        """Initialize the translation unit.

        Args:
            globals_: Global declarations in source order.
            functions: Function definitions in source order.
            strings: ``(label, text)`` pairs for the string literals.
        """
        Node.__init__(self)
        self.globals = globals_
        self.functions = functions
        self.strings = strings
        self.globals_by_name = {}

    def children(self) -> Sequence[Node]:
        """List globals and functions in source order.

        Returns:
            The global declarations followed by the function definitions.
        """
        return list(self.globals) + list(self.functions)


class GlobalVar(Node):
    """A global scalar or array declaration.

    Attributes:
        name: Declared name.
        is_byte: ``True`` for ``byte``, ``False`` for ``int``.
        element_count: Number of elements, or ``0`` for a scalar.
        initializer: Constant initial value of a scalar, ``None`` when the
            scalar defaults to zero.
    """

    __slots__ = ("name", "is_byte", "element_count", "initializer")

    name: str
    is_byte: bool
    element_count: int
    initializer: Optional[int]

    def __init__(self, name: str, is_byte: bool, element_count: int,
                 initializer: Optional[int], line: int = 0, column: int = 0) -> None:
        """Initialize the declaration.

        Args:
            name: Declared name.
            is_byte: ``True`` for ``byte``, ``False`` for ``int``.
            element_count: Number of elements, ``0`` for a scalar.
            initializer: Constant initial value, ``None`` for zero.
            line: 1-based line where the declaration starts.
            column: 1-based column where the declaration starts.
        """
        Node.__init__(self, line, column)
        self.name = name
        self.is_byte = is_byte
        self.element_count = element_count
        self.initializer = initializer


class Param(Node):
    """One declared function parameter.

    Attributes:
        name: Parameter name as written in the source.
        is_byte: ``True`` for a ``byte`` parameter, ``False`` for ``int``.
    """

    __slots__ = ("name", "is_byte")

    name: str
    is_byte: bool

    def __init__(self, name: str, is_byte: bool, line: int = 0, column: int = 0) -> None:
        """Initialize the parameter.

        Args:
            name: Parameter name.
            is_byte: ``True`` for a ``byte`` parameter.
            line: 1-based line where the parameter is declared.
            column: 1-based column where the parameter is declared.
        """
        Node.__init__(self, line, column)
        self.name = name
        self.is_byte = is_byte


class Function(Node):
    """A function definition.

    Attributes:
        name: Function name.
        return_byte: ``True`` when the declared return type is ``byte``.
        params: Declared parameters in call order.
        body: The function body block.
        locals: Reserved for the stage one front end; kept so the node layout
            matches the bootstrap implementation. Always empty today.
        temp_count: Reserved companion of :attr:`locals`; always ``0`` today.
    """

    __slots__ = ("name", "return_byte", "params", "body", "locals", "temp_count")

    name: str
    return_byte: bool
    params: List[Param]
    body: "Block"
    locals: List[Any]
    temp_count: int

    def __init__(self, name: str, return_byte: bool, params: List[Param], body: "Block",
                 line: int = 0, column: int = 0) -> None:
        """Initialize the function.

        Args:
            name: Function name.
            return_byte: ``True`` when the declared return type is ``byte``.
            params: Declared parameters in call order.
            body: The function body block.
            line: 1-based line where the definition starts.
            column: 1-based column where the definition starts.
        """
        Node.__init__(self, line, column)
        self.name = name
        self.return_byte = return_byte
        self.params = params
        self.body = body
        self.locals = []
        self.temp_count = 0

    def children(self) -> Sequence[Node]:
        """List the function body.

        Returns:
            A single element sequence holding :attr:`body`.
        """
        return [self.body]


class Block(Node):
    """A brace delimited statement sequence.

    Attributes:
        statements: Contained statements in source order.
    """

    __slots__ = ("statements",)

    statements: List[Node]

    def __init__(self, statements: List[Node], line: int = 0, column: int = 0) -> None:
        """Initialize the block.

        Args:
            statements: Contained statements in source order.
            line: 1-based line of the opening brace.
            column: 1-based column of the opening brace.
        """
        Node.__init__(self, line, column)
        self.statements = statements

    def children(self) -> Sequence[Node]:
        """List the contained statements.

        Returns:
            The statements in source order.
        """
        return list(self.statements)


class VarDecl(Node):
    """A local variable declaration inside a function body.

    Attributes:
        name: Declared name.
        is_byte: ``True`` for ``byte``, ``False`` for ``int``.
        initializer: Initializer expression, ``None`` when the declaration has
            no initializer and the slot stays untouched.
        slot: Frame slot assigned by the resolver, ``0`` until then.
    """

    __slots__ = ("name", "is_byte", "initializer", "slot")

    name: str
    is_byte: bool
    initializer: Optional[Node]
    slot: int

    def __init__(self, name: str, is_byte: bool, initializer: Optional[Node],
                 line: int = 0, column: int = 0) -> None:
        """Initialize the declaration.

        Args:
            name: Declared name.
            is_byte: ``True`` for ``byte``, ``False`` for ``int``.
            initializer: Initializer expression or ``None``.
            line: 1-based line where the declaration starts.
            column: 1-based column where the declaration starts.
        """
        Node.__init__(self, line, column)
        self.name = name
        self.is_byte = is_byte
        self.initializer = initializer
        self.slot = 0


class If(Node):
    """A conditional statement.

    Attributes:
        condition: Expression tested against zero.
        then_branch: Statement executed when the condition is non-zero.
        else_branch: Statement executed when the condition is zero, or ``None``.
    """

    __slots__ = ("condition", "then_branch", "else_branch")

    condition: Node
    then_branch: Node
    else_branch: Optional[Node]

    def __init__(self, condition: Node, then_branch: Node, else_branch: Optional[Node],
                 line: int = 0, column: int = 0) -> None:
        """Initialize the conditional.

        Args:
            condition: Expression tested against zero.
            then_branch: Statement for the true edge.
            else_branch: Statement for the false edge, or ``None``.
            line: 1-based line of the ``if`` keyword.
            column: 1-based column of the ``if`` keyword.
        """
        Node.__init__(self, line, column)
        self.condition = condition
        self.then_branch = then_branch
        self.else_branch = else_branch

    def children(self) -> Sequence[Node]:
        """List the condition and both branches.

        Returns:
            The condition, the then branch and, when present, the else branch.
        """
        branches = [self.condition, self.then_branch]
        if self.else_branch is not None:
            branches.append(self.else_branch)
        return branches


class While(Node):
    """A pre-tested loop.

    Attributes:
        condition: Expression re-tested before every iteration.
        body: Statement executed while the condition is non-zero.
    """

    __slots__ = ("condition", "body")

    condition: Node
    body: Node

    def __init__(self, condition: Node, body: Node, line: int = 0, column: int = 0) -> None:
        """Initialize the loop.

        Args:
            condition: Expression re-tested before every iteration.
            body: Loop body statement.
            line: 1-based line of the ``while`` keyword.
            column: 1-based column of the ``while`` keyword.
        """
        Node.__init__(self, line, column)
        self.condition = condition
        self.body = body

    def children(self) -> Sequence[Node]:
        """List the condition and the body.

        Returns:
            The condition followed by the body.
        """
        return [self.condition, self.body]


class Return(Node):
    """A ``return`` statement.

    Attributes:
        value: Returned expression, or ``None`` for a bare ``return;``.
    """

    __slots__ = ("value",)

    value: Optional[Node]

    def __init__(self, value: Optional[Node], line: int = 0, column: int = 0) -> None:
        """Initialize the statement.

        Args:
            value: Returned expression or ``None``.
            line: 1-based line of the ``return`` keyword.
            column: 1-based column of the ``return`` keyword.
        """
        Node.__init__(self, line, column)
        self.value = value

    def children(self) -> Sequence[Node]:
        """List the returned expression when present.

        Returns:
            A one element sequence, or an empty sequence for a bare ``return``.
        """
        if self.value is None:
            return []
        return [self.value]


class Break(Node):
    """A ``break`` statement; it carries no payload beyond its position."""

    __slots__ = ()

    def __init__(self, line: int = 0, column: int = 0) -> None:
        """Initialize the statement.

        Args:
            line: 1-based line of the ``break`` keyword.
            column: 1-based column of the ``break`` keyword.
        """
        Node.__init__(self, line, column)


class Continue(Node):
    """A ``continue`` statement; it carries no payload beyond its position."""

    __slots__ = ()

    def __init__(self, line: int = 0, column: int = 0) -> None:
        """Initialize the statement.

        Args:
            line: 1-based line of the ``continue`` keyword.
            column: 1-based column of the ``continue`` keyword.
        """
        Node.__init__(self, line, column)


class ExprStmt(Node):
    """An expression evaluated for its side effects and then discarded.

    Attributes:
        expression: The evaluated expression.
    """

    __slots__ = ("expression",)

    expression: Node

    def __init__(self, expression: Node, line: int = 0, column: int = 0) -> None:
        """Initialize the statement.

        Args:
            expression: The evaluated expression.
            line: 1-based line where the statement starts.
            column: 1-based column where the statement starts.
        """
        Node.__init__(self, line, column)
        self.expression = expression

    def children(self) -> Sequence[Node]:
        """List the wrapped expression.

        Returns:
            A one element sequence holding :attr:`expression`.
        """
        return [self.expression]


class Assign(Node):
    """An assignment statement.

    Assignment is a statement, not an expression, so chained forms such as
    ``a = b = 1`` never reach this node.

    Attributes:
        target: Assignable target, an :class:`Identifier` or an :class:`Index`.
        value: Expression whose value is stored.
    """

    __slots__ = ("target", "value")

    target: Node
    value: Node

    def __init__(self, target: Node, value: Node, line: int = 0, column: int = 0) -> None:
        """Initialize the statement.

        Args:
            target: Assignment target.
            value: Assigned expression.
            line: 1-based line of the target expression.
            column: 1-based column of the target expression.
        """
        Node.__init__(self, line, column)
        self.target = target
        self.value = value

    def children(self) -> Sequence[Node]:
        """List the target and the value.

        Returns:
            The target followed by the value.
        """
        return [self.target, self.value]


class Number(Node):
    """An integer or character literal folded into one node.

    Attributes:
        value: The literal value; character constants keep their byte value.
    """

    __slots__ = ("value",)

    value: int

    def __init__(self, value: int, line: int = 0, column: int = 0) -> None:
        """Initialize the literal.

        Args:
            value: The literal value.
            line: 1-based line where the literal starts.
            column: 1-based column where the literal starts.
        """
        Node.__init__(self, line, column)
        self.value = value


class StringLiteral(Node):
    """A string literal that evaluates to the address of its ``.rodata`` copy.

    Attributes:
        value: Raw literal body with escape sequences still spelled out.
        label: Assembly label of the emitted ``.asciz`` directive.
    """

    __slots__ = ("value", "label")

    value: str
    label: str

    def __init__(self, value: str, label: str, line: int = 0, column: int = 0) -> None:
        """Initialize the literal.

        Args:
            value: Raw literal body, escapes not yet expanded.
            label: Assembly label of the backing ``.asciz`` directive.
            line: 1-based line where the literal starts.
            column: 1-based column where the literal starts.
        """
        Node.__init__(self, line, column)
        self.value = value
        self.label = label


class Identifier(Node):
    """A name reference.

    Attributes:
        name: The referenced name.
        symbol: Symbol bound by the resolver, ``None`` until resolution runs.
    """

    __slots__ = ("name", "symbol")

    name: str
    symbol: Optional["Symbol"]

    def __init__(self, name: str, line: int = 0, column: int = 0) -> None:
        """Initialize the reference.

        Args:
            name: The referenced name.
            line: 1-based line where the name appears.
            column: 1-based column where the name appears.
        """
        Node.__init__(self, line, column)
        self.name = name
        self.symbol = None


class Index(Node):
    """A subscript expression ``base[index]``.

    Attributes:
        base: Array name, character pointer, or another index expression.
        index: Zero based element index.
    """

    __slots__ = ("base", "index")

    base: Node
    index: Node

    def __init__(self, base: Node, index: Node, line: int = 0, column: int = 0) -> None:
        """Initialize the subscript.

        Args:
            base: Expression producing the base address.
            index: Zero based element index expression.
            line: 1-based line of the opening bracket.
            column: 1-based column of the opening bracket.
        """
        Node.__init__(self, line, column)
        self.base = base
        self.index = index

    def children(self) -> Sequence[Node]:
        """List the base and the index.

        Returns:
            The base followed by the index.
        """
        return [self.base, self.index]


class Call(Node):
    """A call of a user defined function.

    Attributes:
        name: Callee name.
        arguments: Argument expressions in call order.
        signature: Callee node bound by the resolver, ``None`` until then.
    """

    __slots__ = ("name", "arguments", "signature")

    name: str
    arguments: List[Node]
    signature: Optional["Function"]

    def __init__(self, name: str, arguments: List[Node], line: int = 0, column: int = 0) -> None:
        """Initialize the call.

        Args:
            name: Callee name.
            arguments: Argument expressions in call order.
            line: 1-based line where the callee name appears.
            column: 1-based column where the callee name appears.
        """
        Node.__init__(self, line, column)
        self.name = name
        self.arguments = arguments
        self.signature = None

    def children(self) -> Sequence[Node]:
        """List the argument expressions.

        Returns:
            The argument expressions in call order.
        """
        return list(self.arguments)


class Print(Node):
    """The ``print`` builtin applied to one or more arguments.

    Attributes:
        arguments: Values printed left to right, without separating spaces.
    """

    __slots__ = ("arguments",)

    arguments: List[Node]

    def __init__(self, arguments: List[Node], line: int = 0, column: int = 0) -> None:
        """Initialize the builtin call.

        Args:
            arguments: Values printed left to right.
            line: 1-based line of the ``print`` keyword.
            column: 1-based column of the ``print`` keyword.
        """
        Node.__init__(self, line, column)
        self.arguments = arguments

    def children(self) -> Sequence[Node]:
        """List the printed expressions.

        Returns:
            The argument expressions in source order.
        """
        return list(self.arguments)


class Putc(Node):
    """The ``putc`` builtin writing the low byte of one value.

    Attributes:
        value: Expression whose low byte is written.
    """

    __slots__ = ("value",)

    value: Node

    def __init__(self, value: Node, line: int = 0, column: int = 0) -> None:
        """Initialize the builtin call.

        Args:
            value: Expression whose low byte is written.
            line: 1-based line of the ``putc`` keyword.
            column: 1-based column of the ``putc`` keyword.
        """
        Node.__init__(self, line, column)
        self.value = value

    def children(self) -> Sequence[Node]:
        """List the written expression.

        Returns:
            A one element sequence holding :attr:`value`.
        """
        return [self.value]


class Getc(Node):
    """The ``getc`` builtin reading one byte from standard input."""

    __slots__ = ()

    def __init__(self, line: int = 0, column: int = 0) -> None:
        """Initialize the builtin call.

        Args:
            line: 1-based line of the ``getc`` keyword.
            column: 1-based column of the ``getc`` keyword.
        """
        Node.__init__(self, line, column)


class Exit(Node):
    """The ``exit`` builtin terminating the program with a status byte.

    Attributes:
        value: Expression whose low byte becomes the exit status.
    """

    __slots__ = ("value",)

    value: Node

    def __init__(self, value: Node, line: int = 0, column: int = 0) -> None:
        """Initialize the builtin call.

        Args:
            value: Expression whose low byte becomes the exit status.
            line: 1-based line of the ``exit`` keyword.
            column: 1-based column of the ``exit`` keyword.
        """
        Node.__init__(self, line, column)
        self.value = value

    def children(self) -> Sequence[Node]:
        """List the status expression.

        Returns:
            A one element sequence holding :attr:`value`.
        """
        return [self.value]


class Unary(Node):
    """A prefix unary operation.

    Attributes:
        operator: Either ``-`` for arithmetic negation or ``!`` for logical
            negation.
        operand: The operand expression.
    """

    __slots__ = ("operator", "operand")

    operator: str
    operand: Node

    def __init__(self, operator: str, operand: Node, line: int = 0, column: int = 0) -> None:
        """Initialize the operation.

        Args:
            operator: ``-`` or ``!``.
            operand: The operand expression.
            line: 1-based line of the operator.
            column: 1-based column of the operator.
        """
        Node.__init__(self, line, column)
        self.operator = operator
        self.operand = operand

    def children(self) -> Sequence[Node]:
        """List the operand.

        Returns:
            A one element sequence holding :attr:`operand`.
        """
        return [self.operand]


class Binary(Node):
    """A binary operation, including comparison and short circuit logic.

    Attributes:
        operator: One of ``+ - * / % < <= > >= == != && ||``.
        left: Left operand, evaluated first.
        right: Right operand, evaluated second.
    """

    __slots__ = ("operator", "left", "right")

    operator: str
    left: Node
    right: Node

    def __init__(self, operator: str, left: Node, right: Node, line: int = 0,
                 column: int = 0) -> None:
        """Initialize the operation.

        Args:
            operator: The operator spelling.
            left: Left operand.
            right: Right operand.
            line: 1-based line of the operator.
            column: 1-based column of the operator.
        """
        Node.__init__(self, line, column)
        self.operator = operator
        self.left = left
        self.right = right

    def children(self) -> Sequence[Node]:
        """List both operands.

        Returns:
            The left operand followed by the right operand.
        """
        return [self.left, self.right]
