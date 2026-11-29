"""RV32I code generator for Z-Lang.

Register allocation is stack based: every local quantity lives in a fixed
frame slot addressed through ``s0``, and every intermediate expression value is
pushed on the operand stack below the frame. ``a0`` carries the value of the
expression being generated, ``t0``/``t1`` are scratch registers, and the
runtime helpers in :mod:`zlang.runtime` provide division, printing and exit.

Only base RV32I instructions are emitted; multiplication, division and
remainder go through the shift/add and restoring division loops of the runtime
so the image never needs the M extension.
"""

from __future__ import annotations

from typing import Dict, List, NoReturn, Optional

from .errors import ZLangError
from . import ast
from .runtime import header_assembly, runtime_assembly, bss_assembly

#: Argument registers in call order. The length must stay in sync with
#: :data:`zlang.parser.MAX_PARAMS`, which rejects wider parameter lists.
ARGUMENT_REGISTERS = ["a0", "a1", "a2", "a3", "a4", "a5", "a6", "a7"]

#: Bytes reserved for locals below ``s0``. At four bytes per slot this is far
#: more than :data:`zlang.semantic.LOCAL_SLOT_LIMIT` slots can fill.
FRAME_SIZE = 1024

#: Kind tag copied from :mod:`zlang.semantic`; kept local so this module does
#: not depend on the resolver at import time.
SYMBOL_GLOBAL = 1

#: Width of an ``int`` element in bytes.
WORD_SIZE = 4

#: Width of a ``byte`` element in bytes.
BYTE_SIZE = 1

#: Amount an index is shifted by for a word sized array (``log2(WORD_SIZE)``).
WORD_SHIFT = 2


def slot_offset(slot: int) -> int:
    """Return the frame offset of a local slot.

    Args:
        slot: Zero based slot index.

    Returns:
        The offset relative to ``s0``; slot ``k`` lives at ``-4*(k+1)`` because
        the saved ``ra`` and ``s0`` occupy the words above the locals.
    """
    return -4 * (slot + 1)


class CodeGenerator:
    """Translate a resolved program into RV32I assembly text.

    Attributes:
        program: Program being generated.
        path: File name used in diagnostics; may be empty.
        lines: Accumulated assembly lines.
        label_counter: Counter behind :meth:`new_label`; keeps labels unique.
        break_labels: Target labels of the enclosing loops, innermost last.
        continue_labels: Restart labels of the enclosing loops, innermost last.
        current_function: Function being generated, or ``None``.
        globals_by_name: Index over the program globals, used to pick word or
            byte access widths.
    """

    program: ast.Program
    path: str
    lines: List[str]
    label_counter: int
    break_labels: List[str]
    continue_labels: List[str]
    current_function: Optional[ast.Function]
    globals_by_name: Dict[str, ast.GlobalVar]

    def __init__(self, program: ast.Program, path: str = "") -> None:
        """Initialize the generator.

        Args:
            program: A program that already went through
                :func:`zlang.semantic.resolve`.
            path: File name reported by diagnostics; empty for anonymous input.
        """
        self.program = program
        self.path = path
        self.lines = []
        self.label_counter = 0
        self.break_labels = []
        self.continue_labels = []
        self.current_function = None
        self.globals_by_name = program.globals_by_name

    def error(self, message: str, node: ast.Node) -> NoReturn:
        """Abort generation with a diagnostic pointing at a node.

        Args:
            message: Description of the code generation problem.
            node: Node whose position is reported.

        Raises:
            ZLangError: Always.
        """
        raise ZLangError(message, getattr(node, "line", 0), getattr(node, "column", 0),
                         self.path)

    def emit(self, text: str) -> None:
        """Append an indented instruction line.

        Args:
            text: Instruction text without leading whitespace.
        """
        self.lines.append("    " + text)

    def label(self, name: str) -> None:
        """Append a label line.

        Args:
            name: Label name without the trailing colon.
        """
        self.lines.append(name + ":")

    def raw(self, text: str) -> None:
        """Append a line verbatim, used for assembler directives.

        Args:
            text: Line content without indentation.
        """
        self.lines.append(text)

    def new_label(self, prefix: str) -> str:
        """Create a fresh internal label.

        Args:
            prefix: Readable hint describing the construct the label belongs to.

        Returns:
            A label such as ``__z_l7_while`` that is unique in the module.
        """
        self.label_counter += 1
        return "__z_l%d_%s" % (self.label_counter, prefix)

    def generate(self) -> str:
        """Generate the complete assembly file.

        The layout is: fixed header, one block per function, the runtime
        helpers, the string literals, the global variables and finally the
        runtime BSS.

        Returns:
            Assembly text terminated by a newline.
        """
        self.lines.extend(header_assembly())
        self.lines.append("")
        for function in self.program.functions:
            self.emit_function(function)
            self.lines.append("")
        self.lines.extend(runtime_assembly())
        self.emit_strings()
        self.emit_globals()
        self.lines.extend(bss_assembly())
        return "\n".join(self.lines) + "\n"

    def emit_strings(self) -> None:
        """Emit the string literal pool, if the program has any literals.

        Literals are emitted verbatim; escape sequences were kept in the token
        text so that ``.asciz`` expands them here.
        """
        if not self.program.strings:
            return
        self.raw("    .section .rodata")
        for label, value in self.program.strings:
            self.label(label)
            self.emit('.asciz "%s"' % value)

    def emit_globals(self) -> None:
        """Emit global variables.

        Scalars go to ``.data`` with their constant initializer, arrays go to
        ``.bss`` and are zero initialized. Word arrays reserve four bytes per
        element, byte arrays one.
        """
        scalars = []
        arrays = []
        for declaration in self.program.globals:
            if declaration.element_count > 0:
                arrays.append(declaration)
            else:
                scalars.append(declaration)
        if scalars:
            self.raw("    .section .data")
            for declaration in scalars:
                self.raw("    .align 2")
                self.raw("    .globl %s" % declaration.name)
                self.label(declaration.name)
                value = declaration.initializer
                if value is None:
                    value = 0
                self.emit(".word %d" % value)
        if arrays:
            self.raw("    .section .bss")
            for declaration in arrays:
                self.raw("    .align 2")
                self.raw("    .globl %s" % declaration.name)
                self.label(declaration.name)
                size = declaration.element_count
                if not declaration.is_byte:
                    size = declaration.element_count * WORD_SIZE
                self.emit(".space %d" % size)

    def emit_function(self, function: ast.Function) -> None:
        """Emit one function, including its prologue and implicit epilogue.

        The prologue saves ``ra`` and ``s0``, rebases ``s0`` on the caller frame
        and opens a fixed size local area. Parameters arrive in ``a0`` to ``a7``
        and are spilled into the first slots.

        Args:
            function: Function to emit.
        """
        self.current_function = function
        self.break_labels = []
        self.continue_labels = []
        self.raw("    .globl %s" % function.name)
        self.label(function.name)
        self.emit("addi sp, sp, -8")
        self.emit("sw ra, 4(sp)")
        self.emit("sw s0, 0(sp)")
        self.emit("mv s0, sp")
        self.emit("addi sp, sp, -%d" % FRAME_SIZE)
        for index, param in enumerate(function.params):
            self.emit("sw %s, %d(s0)" % (ARGUMENT_REGISTERS[index], slot_offset(index)))
        self.emit_statement(function.body)
        # Falling off the end of a function returns zero, matching the language
        # rule that a returning function must declare ``int`` and return 0.
        self.emit("li a0, 0")
        self.emit_epilogue()

    def emit_epilogue(self) -> None:
        """Emit the frame teardown followed by ``ret``."""
        self.emit("mv sp, s0")
        self.emit("lw ra, 4(sp)")
        self.emit("lw s0, 0(sp)")
        self.emit("addi sp, sp, 8")
        self.emit("ret")

    def push(self) -> None:
        """Push ``a0`` on the operand stack."""
        self.emit("addi sp, sp, -4")
        self.emit("sw a0, 0(sp)")

    def pop(self, register: str) -> None:
        """Pop the operand stack into a register.

        Args:
            register: Destination register name.
        """
        self.emit("lw %s, 0(sp)" % register)
        self.emit("addi sp, sp, 4")

    def emit_statement(self, node: ast.Node) -> None:
        """Emit code for one statement.

        Args:
            node: Statement to emit.

        Raises:
            ZLangError: On ``break`` or ``continue`` outside a loop, or on an
                unsupported node type.
        """
        if isinstance(node, ast.Block):
            for statement in node.statements:
                self.emit_statement(statement)
            return
        if isinstance(node, ast.VarDecl):
            # A declaration without an initializer leaves the slot untouched;
            # the language does not promise zero initialized locals.
            if node.initializer is not None:
                self.emit_expression(node.initializer)
                self.emit("sw a0, %d(s0)" % slot_offset(node.slot))
            return
        if isinstance(node, ast.If):
            else_label = self.new_label("else")
            end_label = self.new_label("endif")
            self.emit_expression(node.condition)
            self.emit("beq a0, zero, %s" % else_label)
            self.emit_statement(node.then_branch)
            self.emit("j %s" % end_label)
            self.label(else_label)
            if node.else_branch is not None:
                self.emit_statement(node.else_branch)
            self.label(end_label)
            return
        if isinstance(node, ast.While):
            continue_label = self.new_label("while")
            break_label = self.new_label("endwhile")
            self.label(continue_label)
            self.emit_expression(node.condition)
            self.emit("beq a0, zero, %s" % break_label)
            self.break_labels.append(break_label)
            self.continue_labels.append(continue_label)
            self.emit_statement(node.body)
            self.break_labels.pop()
            self.continue_labels.pop()
            self.emit("j %s" % continue_label)
            self.label(break_label)
            return
        if isinstance(node, ast.Return):
            if node.value is None:
                self.emit("li a0, 0")
            else:
                self.emit_expression(node.value)
            self.emit_epilogue()
            return
        if isinstance(node, ast.Break):
            if not self.break_labels:
                self.error("'break' outside of a loop", node)
            self.emit("j %s" % self.break_labels[-1])
            return
        if isinstance(node, ast.Continue):
            if not self.continue_labels:
                self.error("'continue' outside of a loop", node)
            self.emit("j %s" % self.continue_labels[-1])
            return
        if isinstance(node, ast.Assign):
            self.emit_assignment(node)
            return
        if isinstance(node, ast.ExprStmt):
            self.emit_expression(node.expression)
            return
        self.error("cannot generate code for statement %s" % type(node).__name__, node)

    def emit_assignment(self, node: ast.Assign) -> None:
        """Emit an assignment to a scalar or to a subscript.

        A scalar store goes straight to the global's address or to the local
        frame slot. A subscript store evaluates the base and the index first,
        scaling the index for word arrays, then stores the value.

        Args:
            node: Assignment statement to emit.

        Raises:
            ZLangError: When the target is neither an identifier nor a
                subscript, which would indicate a resolver bug.
        """
        target = node.target
        if isinstance(target, ast.Identifier):
            self.emit_expression(node.value)
            symbol = target.symbol
            if symbol.kind == SYMBOL_GLOBAL:
                self.emit("la t0, %s" % target.name)
                self.emit("sw a0, 0(t0)")
            else:
                self.emit("sw a0, %d(s0)" % slot_offset(symbol.slot))
            return
        if isinstance(target, ast.Index):
            size = self.element_size(target.base)
            self.emit_expression(target.base)
            self.push()
            self.emit_expression(target.index)
            if size == WORD_SIZE:
                self.emit("slli a0, a0, %d" % WORD_SHIFT)
            self.push()
            self.emit_expression(node.value)
            self.pop("t1")
            self.pop("t0")
            self.emit("add t0, t0, t1")
            if size == BYTE_SIZE:
                self.emit("sb a0, 0(t0)")
            else:
                self.emit("sw a0, 0(t0)")
            return
        self.error("invalid assignment target", node)

    def element_size(self, node: ast.Node) -> int:
        """Return the static element width of a subscript base expression.

        String literals and ``byte`` values address bytes; ``int`` arrays and
        integer values address words.

        Args:
            node: Expression used as the base of a subscript.

        Returns:
            :data:`BYTE_SIZE` or :data:`WORD_SIZE`.
        """
        if isinstance(node, ast.StringLiteral):
            return BYTE_SIZE
        if isinstance(node, ast.Identifier):
            symbol = node.symbol
            if symbol.kind == SYMBOL_GLOBAL:
                declaration = self.globals_by_name[node.name]
                if declaration.element_count > 0:
                    if declaration.is_byte:
                        return BYTE_SIZE
                    return WORD_SIZE
                if declaration.is_byte:
                    return BYTE_SIZE
                return WORD_SIZE
            if symbol.is_byte:
                return BYTE_SIZE
            return WORD_SIZE
        if isinstance(node, ast.Call):
            if node.signature is not None and node.signature.return_byte:
                return BYTE_SIZE
            return WORD_SIZE
        return WORD_SIZE

    def emit_expression(self, node: ast.Node) -> None:
        """Emit code computing an expression into ``a0``.

        Args:
            node: Expression to emit.

        Raises:
            ZLangError: On an unsupported node type, which would indicate a
                parser or resolver bug.
        """
        if isinstance(node, ast.Number):
            self.emit("li a0, %d" % node.value)
            return
        if isinstance(node, ast.StringLiteral):
            self.emit("la a0, %s" % node.label)
            return
        if isinstance(node, ast.Identifier):
            self.emit_identifier_load(node)
            return
        if isinstance(node, ast.Index):
            size = self.element_size(node.base)
            self.emit_expression(node.base)
            self.push()
            self.emit_expression(node.index)
            if size == WORD_SIZE:
                self.emit("slli a0, a0, %d" % WORD_SHIFT)
            self.pop("t0")
            self.emit("add t0, t0, a0")
            if size == BYTE_SIZE:
                self.emit("lbu a0, 0(t0)")
            else:
                self.emit("lw a0, 0(t0)")
            return
        if isinstance(node, ast.Call):
            self.emit_call(node)
            return
        if isinstance(node, ast.Print):
            self.emit_print(node)
            return
        if isinstance(node, ast.Putc):
            self.emit_expression(node.value)
            self.emit("call __z_putc")
            return
        if isinstance(node, ast.Getc):
            self.emit("call __z_getc")
            return
        if isinstance(node, ast.Exit):
            self.emit_expression(node.value)
            self.emit("call __z_exit")
            return
        if isinstance(node, ast.Unary):
            self.emit_expression(node.operand)
            if node.operator == "-":
                self.emit("sub a0, zero, a0")
            else:
                # Logical negation without a branch: 1 when the operand is 0.
                self.emit("sltiu a0, a0, 1")
            return
        if isinstance(node, ast.Binary):
            self.emit_binary(node)
            return
        self.error("cannot generate code for expression %s" % type(node).__name__, node)

    def emit_identifier_load(self, node: ast.Identifier) -> None:
        """Load an identifier into ``a0``.

        An array name evaluates to its base address; a scalar global is loaded
        through its address; a local is loaded from its frame slot.

        Args:
            node: Identifier already bound by the resolver.
        """
        symbol = node.symbol
        if symbol.kind == SYMBOL_GLOBAL:
            declaration = self.globals_by_name[node.name]
            if declaration.element_count > 0:
                self.emit("la a0, %s" % node.name)
                return
            self.emit("la t0, %s" % node.name)
            self.emit("lw a0, 0(t0)")
            return
        self.emit("lw a0, %d(s0)" % slot_offset(symbol.slot))

    def emit_call(self, node: ast.Call) -> None:
        """Emit a user defined function call.

        Arguments are evaluated left to right and pushed, then popped into the
        argument registers in reverse so the first argument ends up in ``a0``.

        Args:
            node: Call node whose ``signature`` was bound by the resolver.
        """
        count = len(node.arguments)
        for argument in node.arguments:
            self.emit_expression(argument)
            self.push()
        index = count - 1
        while index >= 0:
            self.pop(ARGUMENT_REGISTERS[index])
            index -= 1
        self.emit("call %s" % node.name)

    def emit_print(self, node: ast.Print) -> None:
        """Emit the ``print`` builtin for every argument.

        String literals and ``byte`` typed values print as NUL terminated
        strings; everything else prints as a signed decimal integer.

        Args:
            node: The ``print`` node to emit.
        """
        for argument in node.arguments:
            if isinstance(argument, ast.StringLiteral):
                self.emit("la a0, %s" % argument.label)
                self.emit("call __z_print_str")
                continue
            if self.is_text_expression(argument):
                self.emit_expression(argument)
                self.emit("call __z_print_str")
                continue
            self.emit_expression(argument)
            self.emit("call __z_print_int")

    def is_text_expression(self, node: ast.Node) -> bool:
        """Decide whether ``print`` should treat a value as a C string.

        Args:
            node: Argument expression to inspect.

        Returns:
            ``True`` for string literals and for variables or parameters
            declared ``byte``. Note that a ``byte`` returning *call* is not
            treated as text, matching the language reference, which only names
            literals and ``byte`` variables.
        """
        if isinstance(node, ast.StringLiteral):
            return True
        if isinstance(node, ast.Identifier):
            symbol = node.symbol
            if symbol.kind == SYMBOL_GLOBAL:
                declaration = self.globals_by_name[node.name]
                return declaration.is_byte
            return symbol.is_byte
        return False

    def emit_binary(self, node: ast.Binary) -> None:
        """Emit a binary operation.

        ``&&`` and ``||`` short circuit and therefore take a dedicated path;
        every other operator evaluates the left operand, pushes it, evaluates
        the right operand and then combines the two.

        Args:
            node: Binary expression to emit.

        Raises:
            ZLangError: On an operator the generator does not know.
        """
        operator = node.operator
        if operator == "&&":
            self.emit_logical_and(node)
            return
        if operator == "||":
            self.emit_logical_or(node)
            return
        self.emit_expression(node.left)
        self.push()
        self.emit_expression(node.right)
        self.pop("t0")
        if operator == "+":
            self.emit("add a0, t0, a0")
            return
        if operator == "-":
            self.emit("sub a0, t0, a0")
            return
        if operator == "*":
            self.emit("mv a1, a0")
            self.emit("mv a0, t0")
            self.emit("call __z_mul")
            return
        if operator == "/":
            self.emit("mv a1, a0")
            self.emit("mv a0, t0")
            self.emit("call __z_div")
            return
        if operator == "%":
            self.emit("mv a1, a0")
            self.emit("mv a0, t0")
            self.emit("call __z_rem")
            return
        if operator == "<":
            self.emit("slt a0, t0, a0")
            return
        if operator == ">":
            self.emit("slt a0, a0, t0")
            return
        if operator == "<=":
            self.emit("slt a0, a0, t0")
            self.emit("xori a0, a0, 1")
            return
        if operator == ">=":
            self.emit("slt a0, t0, a0")
            self.emit("xori a0, a0, 1")
            return
        if operator == "==":
            self.emit("xor a0, t0, a0")
            self.emit("sltiu a0, a0, 1")
            return
        if operator == "!=":
            self.emit("xor a0, t0, a0")
            self.emit("sltu a0, zero, a0")
            return
        self.error("unsupported binary operator '%s'" % operator, node)

    def emit_logical_and(self, node: ast.Binary) -> None:
        """Emit a short circuiting ``&&``.

        Args:
            node: Binary expression whose operator is ``&&``.
        """
        false_label = self.new_label("and_false")
        end_label = self.new_label("and_end")
        self.emit_expression(node.left)
        self.emit("beq a0, zero, %s" % false_label)
        self.emit_expression(node.right)
        self.emit("beq a0, zero, %s" % false_label)
        self.emit("li a0, 1")
        self.emit("j %s" % end_label)
        self.label(false_label)
        self.emit("li a0, 0")
        self.label(end_label)

    def emit_logical_or(self, node: ast.Binary) -> None:
        """Emit a short circuiting ``||``.

        Args:
            node: Binary expression whose operator is ``||``.
        """
        true_label = self.new_label("or_true")
        end_label = self.new_label("or_end")
        self.emit_expression(node.left)
        self.emit("bne a0, zero, %s" % true_label)
        self.emit_expression(node.right)
        self.emit("bne a0, zero, %s" % true_label)
        self.emit("li a0, 0")
        self.emit("j %s" % end_label)
        self.label(true_label)
        self.emit("li a0, 1")
        self.label(end_label)


def generate(program: ast.Program, path: str = "") -> str:
    """Generate RV32I assembly for a resolved program.

    Args:
        program: Program that already went through
            :func:`zlang.semantic.resolve`.
        path: File name reported by diagnostics; empty for anonymous input.

    Returns:
        The complete assembly text, runtime included.

    Raises:
        ZLangError: On a construct the generator cannot handle.
    """
    return CodeGenerator(program, path).generate()
