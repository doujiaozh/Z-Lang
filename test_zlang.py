"""Automated tests for the Z-Lang stage one compiler.

The suite is organised by pipeline stage so a failure points at one layer:

* :class:`LexerTest` covers tokens, escapes, positions and the rejections the
  language mandates (comments, bitwise operators, overflowing literals).
* :class:`ParserTest` covers precedence, associativity, declarations and
  malformed statements.
* :class:`SemanticTest` covers name resolution, scoping and frame slot limits.
* :class:`CodegenTest` inspects the emitted assembly without a toolchain.
* :class:`ProgramTest` builds the sample programs and compares their emulator
  output with ``tests/expected``.
* :class:`BootstrapTest` compiles the stage two compiler with stage one and
  checks that the self compiled assembly is character identical.

The last two groups need the RISC-V binutils and ``rv32emu``; point
``ZLANG_RISCV_BIN`` and ``ZLANG_EMULATOR`` at them before running.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from zlang import ZLangError
from zlang.codegen import generate
from zlang.driver import (
    EMULATOR,
    assemble_source,
    build_program,
    default_linker_script,
    link_object,
    objcopy_binary,
    read_source,
    write_text,
)
from zlang.lexer import tokenize
from zlang.parser import parse
from zlang.semantic import resolve

#: Directory holding the sample programs.
PROGRAMS = ROOT / "tests" / "programs"

#: Directory holding the expected program output.
EXPECTED = ROOT / "tests" / "expected"

#: Scratch directory for build artifacts.
BUILD = ROOT / "build" / "test_zlang"

#: Source of the stage two compiler used by the bootstrap tests.
COMPILER_SOURCE = ROOT / "src" / "zcc.z"

#: Instruction budget granted to a self compilation run.
MAX_STEPS = "900000000"


def ensure(path: Path) -> Path:
    """Create a directory tree if it is missing.

    Args:
        path: Directory that must exist.

    Returns:
        The same path, so callers can use it inline.
    """
    if not path.is_dir():
        path.mkdir(parents=True)
    return path


def emulator_run(binary: Path, stdin_path: Optional[Path] = None,
                 steps: str = "100000000") -> "subprocess.CompletedProcess[bytes]":
    """Run a program image on the emulator.

    Args:
        binary: Raw ``.bin`` image to execute.
        stdin_path: Optional file fed to the program as standard input.
        steps: Instruction budget passed as ``--max-steps``.

    Returns:
        The completed emulator process with captured output.
    """
    command = [EMULATOR, "--max-steps", steps]
    if stdin_path is not None:
        command.extend(["--input", str(stdin_path)])
    command.append(str(binary))
    return subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=3600,
    )


def assemble_and_link(assembly_path: Path, directory: Path, stem: str) -> Path:
    """Assemble, link and flatten an assembly file.

    Args:
        assembly_path: Assembly file to build.
        directory: Directory receiving the intermediate files.
        stem: Base name for the produced files.

    Returns:
        Path of the resulting ``.bin`` image.
    """
    ensure(directory)
    object_path = directory / (stem + ".o")
    elf_path = directory / (stem + ".elf")
    binary_path = directory / (stem + ".bin")
    assemble_source(str(assembly_path), str(object_path))
    script = default_linker_script(str(directory))
    link_object(str(object_path), str(elf_path), script)
    objcopy_binary(str(elf_path), str(binary_path))
    return binary_path


class LexerTest(unittest.TestCase):
    """Token level behaviour, including everything the language rejects."""

    def test_keywords(self) -> None:
        """Every reserved word scans as a keyword and not as an identifier."""
        tokens = tokenize("int byte if else while return break continue print putc getc exit")
        self.assertEqual([token.kind for token in tokens[:-1]], ["keyword"] * 12)

    def test_identifier_and_number(self) -> None:
        """Identifiers keep underscores and numbers keep their value."""
        tokens = tokenize("value_1 0 4096")
        self.assertEqual([token.kind for token in tokens[:-1]], ["ident", "number", "number"])
        self.assertEqual([token.value for token in tokens[:-1]], ["value_1", 0, 4096])

    def test_operator_table(self) -> None:
        """Two character operators win over the single character table."""
        tokens = tokenize("= ( ) { } [ ] ; , + - * / % ! < <= > >= == != && ||")
        values = [token.value for token in tokens[:-1]]
        self.assertEqual(
            values,
            ["=", "(", ")", "{", "}", "[", "]", ";", ",", "+", "-", "*", "/", "%", "!",
             "<", "<=", ">", ">=", "==", "!=", "&&", "||"],
        )

    def test_character_escapes(self) -> None:
        """Character constants decode their escape sequences."""
        tokens = tokenize(r"'a' '\n' '\t' '\0' '\\'")
        values = [token.value for token in tokens[:-1]]
        self.assertEqual(values, [97, 10, 9, 0, 92])

    def test_string_span_excludes_quotes(self) -> None:
        """A string token holds the body only, without the surrounding quotes."""
        tokens = tokenize('"abc"')
        self.assertEqual(tokens[0].kind, "string")
        self.assertEqual(tokens[0].value, "abc")

    def test_line_and_column(self) -> None:
        """Positions are 1-based and reset the column on every newline."""
        tokens = tokenize("int a;\n  int b;")
        target = [token for token in tokens if token.value == "b"][0]
        self.assertEqual((target.line, target.column), (2, 7))

    def test_comments_rejected(self) -> None:
        """Z-Lang has no comment syntax, so neither form may scan."""
        for source in ("// x", "/* x */"):
            with self.assertRaises(ZLangError):
                tokenize(source)

    def test_bitwise_rejected(self) -> None:
        """Bitwise operators are rejected with a pointer to the logical form."""
        for source in ("1 & 2", "1 | 2"):
            with self.assertRaises(ZLangError):
                tokenize(source)

    def test_unterminated_constructs(self) -> None:
        """Unterminated literals and overflowing integers are lexical errors."""
        for source in ('"abc', "'a", "2147483648"):
            with self.assertRaises(ZLangError):
                tokenize(source)


class ParserTest(unittest.TestCase):
    """Grammar level behaviour: precedence, declarations and diagnostics."""

    def test_arithmetic_precedence(self) -> None:
        """``*`` binds tighter than ``+``."""
        program = parse("int main() { return 1 + 2 * 3; }")
        value = program.functions[0].body.statements[0].value
        self.assertEqual(value.operator, "+")
        self.assertEqual(value.right.operator, "*")

    def test_comparison_binds_tighter_than_and(self) -> None:
        """``<`` binds tighter than ``&&``."""
        program = parse("int main() { return 1 < 2 && 3 < 4; }")
        value = program.functions[0].body.statements[0].value
        self.assertEqual(value.operator, "&&")
        self.assertEqual(value.left.operator, "<")

    def test_right_associative_unary(self) -> None:
        """Prefix operators nest to the right."""
        program = parse("int main() { return - - 3; }")
        value = program.functions[0].body.statements[0].value
        self.assertEqual(value.operator, "-")
        self.assertEqual(value.operand.operator, "-")

    def test_dangling_else(self) -> None:
        """An ``else`` binds to the nearest unmatched ``if``."""
        source = "int main() { if (1) if (2) return 1; else return 2; return 0; }"
        outer = parse(source).functions[0].body.statements[0]
        self.assertIsNone(outer.else_branch)
        self.assertIsNotNone(outer.then_branch.else_branch)

    def test_globals_and_arrays(self) -> None:
        """Global scalars, word arrays and byte arrays keep their shape."""
        program = parse("int g = 5; int t[4]; byte b[8]; int main() { return 0; }")
        self.assertEqual(program.globals[0].initializer, 5)
        self.assertEqual(program.globals[1].element_count, 4)
        self.assertTrue(program.globals[2].is_byte)

    def test_chained_assignment_rejected(self) -> None:
        """Assignment is a statement, so ``a = b = 1`` cannot parse."""
        with self.assertRaises(ZLangError):
            parse("int main() { int a; int b; a = b = 1; return 0; }")

    def test_missing_semicolon(self) -> None:
        """A missing semicolon is reported at the offending token."""
        with self.assertRaises(ZLangError):
            parse("int main() { return 1 }")

    def test_call_and_index(self) -> None:
        """Calls and subscripts parse as postfix expressions."""
        program = parse("int f(int a) { return a; } int main() { return f(1) + 2; }")
        value = program.functions[1].body.statements[0].value
        self.assertEqual(value.left.name, "f")
        self.assertEqual(len(value.left.arguments), 1)


class SemanticTest(unittest.TestCase):
    """Name resolution, scoping rules and frame slot accounting."""

    def test_undeclared_identifier(self) -> None:
        """Reading an undeclared name is an error."""
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return missing; }"))

    def test_duplicate_local_in_same_block(self) -> None:
        """Two declarations of one name in the same block collide."""
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { int a; int a; return 0; }"))

    def test_shadowing_across_blocks_allowed(self) -> None:
        """An inner block may shadow a name from an enclosing block."""
        resolve(parse("int main() { int a; { int a; a = 1; } return 0; }"))

    def test_call_arity_mismatch(self) -> None:
        """Calling with the wrong argument count is rejected."""
        with self.assertRaises(ZLangError):
            resolve(parse("int f(int a) { return a; } int main() { return f(); }"))

    def test_undefined_function(self) -> None:
        """Calling an unknown function is rejected."""
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return g(1); }"))

    def test_array_assignment_rejected(self) -> None:
        """An array name is an address and cannot be assigned to."""
        with self.assertRaises(ZLangError):
            resolve(parse("int t[4]; int main() { t = 1; return 0; }"))

    def test_local_slot_limit(self) -> None:
        """A function needing more slots than the frame allows is rejected."""
        body = "\n".join("        int v%d;" % index for index in range(230))
        source = "int main() {\n    while (1) {\n%s\n        return 0;\n    }\n}\n" % body
        with self.assertRaises(ZLangError):
            resolve(parse(source))


class CodegenTest(unittest.TestCase):
    """Assembly level assertions that need no external toolchain."""

    def assembly(self, source: str) -> str:
        """Compile a source string down to assembly text.

        Args:
            source: Z-Lang program text.

        Returns:
            The generated assembly.
        """
        return generate(resolve(parse(source)))

    def test_stack_balance(self) -> None:
        """Every operand stack push is matched by exactly one pop."""
        text = self.assembly("int main() { int a; a = (1 + 2) * (3 - 4); return a; }")
        pushes = text.count("addi sp, sp, -4")
        pops = text.count("addi sp, sp, 4")
        self.assertEqual(pushes, pops)

    def test_byte_array_uses_byte_access(self) -> None:
        """Byte arrays use ``sb``/``lbu`` and never scale the index."""
        text = self.assembly("byte b[8]; int main() { b[1] = 65; return b[1]; }")
        self.assertIn("sb a0, 0(t0)", text)
        self.assertIn("lbu a0, 0(t0)", text)

    def test_word_array_scales_index(self) -> None:
        """Word arrays shift the index by two and use ``sw``."""
        text = self.assembly("int t[4]; int main() { t[2] = 7; return t[2]; }")
        self.assertIn("slli a0, a0, 2", text)

    def test_no_m_extension(self) -> None:
        """Multiplication, division and remainder never emit M instructions."""
        text = self.assembly("int main() { return 7 * 3 / 2 % 5; }")
        for mnemonic in ("mul ", "mulh", "div ", "divu", "rem ", "remu"):
            self.assertNotIn(mnemonic, text)

    def test_runtime_is_embedded(self) -> None:
        """Every program carries the runtime helpers it may need."""
        text = self.assembly("int main() { return 0; }")
        for symbol in ("_start", "__z_putc", "__z_print_int", "__z_div", "__z_rem"):
            self.assertIn(symbol, text)

    def test_labels_unique(self) -> None:
        """Internal labels are unique across the whole module."""
        text = self.assembly(
            "int main() { int i; i = 0; while (i < 3) { i = i + 1; } "
            "while (i < 6) { i = i + 1; } return i; }")
        labels = [line[:-1] for line in text.splitlines() if line.startswith("__z_l")]
        self.assertEqual(len(labels), len(set(labels)))


class ProgramTest(unittest.TestCase):
    """Build the sample programs and compare their emulator output."""

    def check(self, name: str) -> None:
        """Build one sample program and compare its output with the expected file.

        Args:
            name: Program name without the ``.z`` suffix.
        """
        source = PROGRAMS / (name + ".z")
        expected = (EXPECTED / (name + ".txt")).read_text(encoding="utf-8")
        directory = ensure(BUILD / "programs" / name)
        built = build_program(str(source), str(directory))
        completed = emulator_run(built["binary"])
        self.assertEqual(completed.returncode, 0,
                         completed.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(completed.stdout.decode("utf-8", errors="replace"), expected)

    def test_hello(self) -> None:
        """``hello.z`` prints its greeting."""
        self.check("hello")

    def test_arithmetic(self) -> None:
        """``arithmetic.z`` exercises the integer operators."""
        self.check("arithmetic")

    def test_control(self) -> None:
        """``control.z`` exercises branches and loops."""
        self.check("control")

    def test_arrays(self) -> None:
        """``arrays.z`` exercises word and byte arrays."""
        self.check("arrays")

    def test_fibonacci(self) -> None:
        """``fib.z`` computes a recursive Fibonacci value."""
        self.check("fib")

    def test_features(self) -> None:
        """``features.z`` exercises the builtins and string handling."""
        self.check("features")


class BootstrapTest(unittest.TestCase):
    """Self compilation: stage one must produce byte identical assembly."""

    @classmethod
    def setUpClass(cls) -> None:
        """Build stage one and let it compile its own source once."""
        cls.work = ensure(BUILD / "bootstrap")
        cls.stage1 = build_program(str(COMPILER_SOURCE), str(ensure(cls.work / "stage1")))
        self_out = cls.work / "zcc_self.s"
        completed = emulator_run(cls.stage1["binary"], COMPILER_SOURCE, MAX_STEPS)
        write_text(str(self_out), completed.stdout.decode("utf-8", errors="replace"))
        cls.self_output = self_out
        cls.self_returncode = completed.returncode

    def test_self_compile_succeeds(self) -> None:
        """The stage two compiler exits cleanly when compiling itself."""
        self.assertEqual(self.self_returncode, 0)

    def test_self_compile_matches_stage_one(self) -> None:
        """Self compiled assembly is character identical to stage one output."""
        reference = read_source(str(self.stage1["assembly"]))
        produced = read_source(str(self.self_output))
        self.assertEqual(len(reference), len(produced))
        self.assertEqual(reference, produced)

    def test_stage_two_compiles_fib(self) -> None:
        """Stage two compiles ``fib.z`` to the same assembly as stage one."""
        stage2 = assemble_and_link(
            self.self_output, ensure(self.work / "stage2"), "zcc2")
        fib_source = PROGRAMS / "fib.z"
        produced = self.work / "fib_by_stage2.s"
        completed = emulator_run(stage2, fib_source, MAX_STEPS)
        self.assertEqual(completed.returncode, 0)
        write_text(str(produced), completed.stdout.decode("utf-8", errors="replace"))
        reference = build_program(str(fib_source), str(ensure(self.work / "fib1")))
        self.assertEqual(read_source(str(reference["assembly"])),
                         read_source(str(produced)))

    def test_stage_two_binary_matches_expected_output(self) -> None:
        """The program built by stage two prints the expected result."""
        stage2 = assemble_and_link(
            self.self_output, ensure(self.work / "stage2"), "zcc2")
        produced = self.work / "fib_by_stage2.s"
        if not produced.is_file():
            step = emulator_run(stage2, PROGRAMS / "fib.z", MAX_STEPS)
            write_text(str(produced), step.stdout.decode("utf-8", errors="replace"))
        binary = assemble_and_link(produced, ensure(self.work / "fib2"), "fib2")
        completed = emulator_run(binary)
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.decode("utf-8", errors="replace"), "fib(10)=55\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
