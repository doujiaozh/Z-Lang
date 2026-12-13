"""RV32I code generator for Z-Lang.

Register allocation is stack based: every local quantity lives in a fixed
frame slot addressed through s0, and every intermediate expression value is
pushed on the operand stack below the frame.
"""

from .errors import ZLangError
from . import ast
from .runtime import (
    header_assembly,
    runtime_assembly,
    runtime_assembly_m,
    bss_assembly,
)

ARGUMENT_REGISTERS = ["a0", "a1", "a2", "a3", "a4", "a5", "a6", "a7"]

FRAME_SIZE = 1024

LOOP_DEPTH_LIMIT = 40

SYMBOL_GLOBAL = 1

WORD_SIZE = 4

BYTE_SIZE = 1

WORD_SHIFT = 2


def slot_offset(slot):
    return -4 * (slot + 1)


M_EXT_MULTIPLY = "mul a0, t0, a0"
M_EXT_DIVIDE = "div a0, t0, a0"
M_EXT_REMAINDER = "rem a0, t0, a0"


class CodeGenerator:
    def __init__(self, program, path="", m_ext=False, overrides=None):
        self.program = program
        self.path = path
        self.m_ext = m_ext
        self.overrides = dict(overrides or {})
        self.lines = []
        self.label_counter = 0
        self.break_labels = []
        self.continue_labels = []
        self.current_function = None
        self.globals_by_name = program.globals_by_name

    def error(self, message, node):
        raise ZLangError(message, getattr(node, "line", 0), getattr(node, "column", 0),
                         self.path)

    def emit(self, text):
        self.lines.append("    " + text)

    def label(self, name):
        self.lines.append(name + ":")

    def raw(self, text):
        self.lines.append(text)

    def new_label(self, prefix):
        self.label_counter += 1
        return "__z_l%d_%s" % (self.label_counter, prefix)

    def generate(self):
        self.lines.extend(header_assembly())
        self.lines.append("")
        for function in self.program.functions:
            self.emit_function(function)
            self.lines.append("")
        if self.m_ext:
            self.lines.extend(runtime_assembly_m())
        else:
            self.lines.extend(runtime_assembly())
        self.emit_strings()
        self.emit_globals()
        self.lines.extend(bss_assembly())
        return "\n".join(self.lines) + "\n"

    def emit_strings(self):
        if not self.program.strings:
            return
        self.raw("    .section .rodata")
        for label, value in self.program.strings:
            self.label(label)
            self.emit('.asciz "%s"' % value)

    def emit_globals(self):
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
                if declaration.name in self.overrides:
                    value = self.overrides[declaration.name]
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

    def emit_function(self, function):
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
        self.emit("li a0, 0")
        self.emit_epilogue()

    def emit_epilogue(self):
        self.emit("mv sp, s0")
        self.emit("lw ra, 4(sp)")
        self.emit("lw s0, 0(sp)")
        self.emit("addi sp, sp, 8")
        self.emit("ret")

    def push(self):
        self.emit("addi sp, sp, -4")
        self.emit("sw a0, 0(sp)")

    def pop(self, register):
        self.emit("lw %s, 0(sp)" % register)
        self.emit("addi sp, sp, 4")

    def emit_statement(self, node):
        if isinstance(node, ast.Block):
            for statement in node.statements:
                self.emit_statement(statement)
            return
        if isinstance(node, ast.VarDecl):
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
            if len(self.break_labels) >= LOOP_DEPTH_LIMIT:
                self.error("loops are nested more than %d deep" % LOOP_DEPTH_LIMIT, node)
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

    def emit_assignment(self, node):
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

    def element_size(self, node):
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

    def emit_expression(self, node):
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
                self.emit("sltiu a0, a0, 1")
            return
        if isinstance(node, ast.Binary):
            self.emit_binary(node)
            return
        self.error("cannot generate code for expression %s" % type(node).__name__, node)

    def emit_identifier_load(self, node):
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

    def emit_call(self, node):
        count = len(node.arguments)
        for argument in node.arguments:
            self.emit_expression(argument)
            self.push()
        index = count - 1
        while index >= 0:
            self.pop(ARGUMENT_REGISTERS[index])
            index -= 1
        self.emit("call %s" % node.name)

    def emit_print(self, node):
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

    def is_text_expression(self, node):
        if isinstance(node, ast.StringLiteral):
            return True
        if isinstance(node, ast.Identifier):
            symbol = node.symbol
            if symbol.kind == SYMBOL_GLOBAL:
                declaration = self.globals_by_name[node.name]
                return declaration.is_byte
            return symbol.is_byte
        return False

    def emit_binary(self, node):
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
            if self.m_ext:
                self.emit(M_EXT_MULTIPLY)
                return
            self.emit("mv a1, a0")
            self.emit("mv a0, t0")
            self.emit("call __z_mul")
            return
        if operator == "/":
            if self.m_ext:
                self.emit_m_divmod(M_EXT_DIVIDE, "mdiv")
                return
            self.emit("mv a1, a0")
            self.emit("mv a0, t0")
            self.emit("call __z_div")
            return
        if operator == "%":
            if self.m_ext:
                self.emit_m_divmod(M_EXT_REMAINDER, "mrem")
                return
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

    def emit_m_divmod(self, mnemonic, prefix):
        """Emit one M extension division with an explicit divide by zero path.

        RV32M leaves the divide by zero result implementation defined, so the
        compiler refuses to depend on it: the zero case jumps straight to a
        literal 0, which is bit for bit what ``__z_div`` and ``__z_rem`` return
        on the pure RV32I path.  Both images agree on every input, including
        ``INT_MIN / -1``, which the hardware answers with ``INT_MIN`` anyway.

        Label budget: three ids per operation, taken from the same counter the
        bootstrap compiler uses, so ``-m`` and ``--set zcc_m_ext=1`` emit the
        same text.
        """
        main_label = self.label_counter + 1
        zero_label = main_label + 1
        done_label = main_label + 2
        self.label_counter = done_label
        self.emit("beq a0, zero, __z_%s_zero_%d" % (prefix, zero_label))
        self.raw("__z_%s_%d:" % (prefix, main_label))
        self.emit(mnemonic)
        self.emit("j __z_%s_done_%d" % (prefix, done_label))
        self.raw("__z_%s_zero_%d:" % (prefix, zero_label))
        self.emit("li a0, 0")
        self.raw("__z_%s_done_%d:" % (prefix, done_label))

    def emit_logical_and(self, node):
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

    def emit_logical_or(self, node):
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


def generate(program, path="", m_ext=False, overrides=None):
    return CodeGenerator(program, path, m_ext=m_ext, overrides=overrides).generate()
