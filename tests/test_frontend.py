"""Focused front end tests for the Z-Lang stage one compiler.

This module is the quick feedback loop: it exercises the lexer, parser,
resolver and code generator on small snippets, plus a handful of whole program
runs. It deliberately overlaps with ``test_zlang.py``; that suite is the
authoritative gate used by CI, while this one is convenient while developing.

Run it with:

    python -m unittest tests.test_frontend
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from zlang import ZLangError
from zlang.lexer import tokenize
from zlang.parser import parse
from zlang.semantic import resolve
from zlang.codegen import generate
from zlang.driver import compile_and_run

#: Directory holding the sample programs.
PROGRAMS = ROOT / "tests" / "programs"

#: Directory holding the expected program output.
EXPECT = ROOT / "tests" / "expected"


class LexerTests(unittest.TestCase):
    """Token level behaviour of the scanner."""

    def test_keywords_and_identifiers(self) -> None:
        """Keywords and identifiers are distinguished, and ``eof`` closes."""
        tokens = tokenize("int value while name_1")
        kinds = [token.kind for token in tokens]
        self.assertEqual(kinds, ["keyword", "ident", "keyword", "ident", "eof"])

    def test_numbers_and_characters(self) -> None:
        """Decimal literals keep their value; character constants decode."""
        tokens = tokenize("0 42 2147483647 'a' '\\n'")
        values = [token.value for token in tokens[:-1]]
        self.assertEqual(values, [0, 42, 2147483647, 97, 10])

    def test_string_keeps_escapes(self) -> None:
        """String tokens keep escapes unexpanded for the assembler."""
        tokens = tokenize(r'"a\nb"')
        self.assertEqual(tokens[0].kind, "string")
        self.assertEqual(tokens[0].value, r"a\nb")

    def test_two_character_operators(self) -> None:
        """Two character operators are scanned as single tokens."""
        tokens = tokenize("== != <= >= && ||")
        self.assertEqual([token.value for token in tokens[:-1]],
                         ["==", "!=", "<=", ">=", "&&", "||"])

    def test_positions_are_tracked(self) -> None:
        """Tokens carry 1-based line and column information."""
        tokens = tokenize("int a;\nint b;")
        target = [token for token in tokens if token.value == "b"][0]
        self.assertEqual((target.line, target.column), (2, 5))

    def test_comment_syntax_is_rejected(self) -> None:
        """The language has no comment syntax at all."""
        for text in ("// nope", "/* nope */"):
            with self.assertRaises(ZLangError):
                tokenize(text)

    def test_integer_overflow_is_rejected(self) -> None:
        """A literal above ``INT_MAX`` does not fit the 32 bit model."""
        with self.assertRaises(ZLangError):
            tokenize("2147483648")

    def test_unterminated_string_is_rejected(self) -> None:
        """A string that runs into the end of input is an error."""
        with self.assertRaises(ZLangError):
            tokenize('"abc')

    def test_bitwise_operators_are_rejected(self) -> None:
        """``&`` and ``|`` are reserved for the logical operators."""
        for text in ("1 & 2", "1 | 2"):
            with self.assertRaises(ZLangError):
                tokenize(text)


class ParserTests(unittest.TestCase):
    """Grammar level behaviour of the recursive descent parser."""

    def test_precedence(self) -> None:
        """``*`` binds tighter than ``+``."""
        program = parse("int main() { return 1 + 2 * 3; }")
        body = program.functions[0].body.statements[0]
        self.assertEqual(body.value.operator, "+")
        self.assertEqual(body.value.right.operator, "*")

    def test_dangling_else_binds_to_inner_if(self) -> None:
        """An ``else`` binds to the innermost open ``if``."""
        source = "int main() { if (1) if (0) return 1; else return 2; return 0; }"
        program = parse(source)
        outer = program.functions[0].body.statements[0]
        self.assertIsNone(outer.else_branch)
        self.assertEqual(type(outer.then_branch).__name__, "If")
        self.assertIsNotNone(outer.then_branch.else_branch)

    def test_assignment_is_a_statement(self) -> None:
        """Assignment produces an ``Assign`` statement node."""
        program = parse("int main() { int a; a = 3; return a; }")
        statement = program.functions[0].body.statements[1]
        self.assertEqual(type(statement).__name__, "Assign")

    def test_chained_assignment_is_rejected(self) -> None:
        """``a = b = 1`` cannot parse because assignment is not an expression."""
        with self.assertRaises(ZLangError):
            parse("int main() { int a; int b; a = b = 1; return 0; }")

    def test_missing_semicolon_is_reported(self) -> None:
        """A missing statement terminator is a syntax error."""
        with self.assertRaises(ZLangError):
            parse("int main() { return 1 }")

    def test_array_and_global_parsing(self) -> None:
        """Global declarations record element counts and element types."""
        program = parse("int t[4]; byte b[8]; int main() { return 0; }")
        self.assertEqual(program.globals[0].element_count, 4)
        self.assertTrue(program.globals[1].is_byte)
        self.assertEqual(program.globals[1].element_count, 8)

    def test_print_arguments(self) -> None:
        """``print`` accepts a variadic argument list."""
        program = parse('int main() { print("x", 1, y); return 0; }')
        statement = program.functions[0].body.statements[0]
        self.assertEqual(len(statement.expression.arguments), 3)


class SemanticTests(unittest.TestCase):
    """Name resolution and scoping rules."""

    def test_undeclared_name(self) -> None:
        """An unknown name is rejected during resolution."""
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return missing; }"))

    def test_duplicate_local(self) -> None:
        """Redeclaring a name in one block is rejected."""
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { int a; int a; return 0; }"))

    def test_call_arity(self) -> None:
        """The argument count must match the declaration."""
        with self.assertRaises(ZLangError):
            resolve(parse("int f(int a) { return a; } int main() { return f(); }"))

    def test_undefined_function(self) -> None:
        """Calling an undeclared function is rejected."""
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return g(1); }"))

    def test_array_is_not_assignable(self) -> None:
        """An array name cannot appear on the left of an assignment."""
        with self.assertRaises(ZLangError):
            resolve(parse("int t[4]; int main() { t = 1; return 0; }"))

    def test_slot_limit(self) -> None:
        """Exceeding the frame slot budget is reported as a compile error."""
        declarations = "\n".join("        int v%d;" % index for index in range(230))
        source = "int main() {\n    while (1) {\n%s\n        return 0;\n    }\n}\n" % declarations
        with self.assertRaises(ZLangError):
            resolve(parse(source))


class CodegenTests(unittest.TestCase):
    """Assembly level assertions that need no toolchain."""

    def assembly(self, source: str) -> str:
        """Compile a source string down to assembly text.

        Args:
            source: Z-Lang program text.

        Returns:
            The generated assembly.
        """
        return generate(resolve(parse(source)))

    def test_pushes_and_pops_balance(self) -> None:
        """Operand stack pushes and pops stay balanced."""
        assembly = self.assembly(
            "int main() { int a; a = (1 + 2) * (3 - 4); print(a); return 0; }")
        pushes = sum(1 for line in assembly.splitlines() if "addi sp, sp, -4" in line)
        pops = sum(1 for line in assembly.splitlines() if "addi sp, sp, 4" in line)
        self.assertEqual(pushes, pops)

    def test_byte_index_uses_byte_load(self) -> None:
        """Byte arrays are read and written one byte at a time."""
        assembly = self.assembly("byte b[8]; int main() { b[1] = 65; return b[1]; }")
        self.assertIn("sb a0, 0(t0)", assembly)
        self.assertIn("lbu a0, 0(t0)", assembly)

    def test_word_index_scales_by_four(self) -> None:
        """Word arrays scale the index by four through a shift."""
        assembly = self.assembly("int t[4]; int main() { t[2] = 7; return t[2]; }")
        self.assertIn("slli a0, a0, 2", assembly)
        self.assertIn("sw a0, 0(t0)", assembly)

    def test_no_m_extension_mnemonics(self) -> None:
        """No M extension mnemonic may appear in the output."""
        assembly = self.assembly("int main() { return 7 * 3 / 2 % 5; }")
        forbidden = ("mul ", "mulh", "mulhu", "div ", "divu", "rem ", "remu")
        for mnemonic in forbidden:
            self.assertNotIn(mnemonic, assembly)

    def test_loop_labels_are_unique(self) -> None:
        """Loop labels never collide, even for sibling loops."""
        assembly = self.assembly(
            "int main() { int i; i = 0; while (i < 3) { i = i + 1; } "
            "while (i < 6) { i = i + 1; } return i; }")
        labels = [line for line in assembly.splitlines() if line.startswith("__z_l")]
        self.assertEqual(len(labels), len(set(labels)))


class ProgramTests(unittest.TestCase):
    """Build the sample programs and compare their emulator output."""

    def run_program(self, name: str) -> None:
        """Build and run one sample program, comparing its output.

        Args:
            name: Program name without the ``.z`` suffix.
        """
        source = PROGRAMS / (name + ".z")
        expected_path = EXPECT / (name + ".txt")
        with open(expected_path, "r", encoding="utf-8") as handle:
            expected = handle.read()
        result = compile_and_run(str(source), build_dir=str(ROOT / "build" / "tests"))
        self.assertEqual(result["returncode"], 0, result["stderr"].decode("utf-8", "replace"))
        actual = result["stdout"].decode("utf-8", "replace")
        self.assertEqual(actual, expected)

    def test_hello(self) -> None:
        """``hello.z`` prints its greeting."""
        self.run_program("hello")

    def test_arithmetic(self) -> None:
        """``arithmetic.z`` exercises the integer operators."""
        self.run_program("arithmetic")

    def test_control_flow(self) -> None:
        """``control.z`` exercises branches and loops."""
        self.run_program("control")

    def test_arrays(self) -> None:
        """``arrays.z`` exercises word and byte arrays."""
        self.run_program("arrays")

    def test_fibonacci(self) -> None:
        """``fib.z`` computes a recursive Fibonacci value."""
        self.run_program("fib")


class ToolchainTests(unittest.TestCase):
    """Sanity checks that the external toolchain is reachable."""

    def test_toolchain_present(self) -> None:
        """The assembler and the emulator must both be installed."""
        from zlang.driver import tool_path, EMULATOR

        self.assertIsNotNone(tool_path("riscv32-unknown-elf-as"))
        self.assertTrue(os.path.isfile(EMULATOR))


if __name__ == "__main__":
    unittest.main(verbosity=2)
