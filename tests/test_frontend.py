import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from zlang import ZLangError
from zlang.lexer import tokenize
from zlang.parser import parse
from zlang.semantic import resolve
from zlang.codegen import generate
from zlang.driver import compile_and_run

PROGRAMS = ROOT / "tests" / "programs"
EXPECT = ROOT / "tests" / "expected"


class LexerTests(unittest.TestCase):
    def test_keywords_and_identifiers(self):
        tokens = tokenize("int value while name_1")
        kinds = [token.kind for token in tokens]
        self.assertEqual(kinds, ["keyword", "ident", "keyword", "ident", "eof"])

    def test_numbers_and_characters(self):
        tokens = tokenize("0 42 2147483647 'a' '\\n'")
        values = [token.value for token in tokens[:-1]]
        self.assertEqual(values, [0, 42, 2147483647, 97, 10])

    def test_string_keeps_escapes(self):
        tokens = tokenize(r'"a\nb"')
        self.assertEqual(tokens[0].kind, "string")
        self.assertEqual(tokens[0].value, r"a\nb")

    def test_two_character_operators(self):
        tokens = tokenize("== != <= >= && ||")
        self.assertEqual([token.value for token in tokens[:-1]],
                         ["==", "!=", "<=", ">=", "&&", "||"])

    def test_positions_are_tracked(self):
        tokens = tokenize("int a;\nint b;")
        target = [token for token in tokens if token.value == "b"][0]
        self.assertEqual((target.line, target.column), (2, 5))

    def test_comments_are_trivia(self):
        plain = tokenize("int a; int b;")
        annotated = tokenize("// head\nint a; /* mid */ int b; // tail\n")
        self.assertEqual([(token.kind, token.value) for token in plain],
                         [(token.kind, token.value) for token in annotated])

    def test_unterminated_block_comment_is_rejected(self):
        with self.assertRaises(ZLangError):
            tokenize("int a; /* still open")

    def test_integer_overflow_is_rejected(self):
        with self.assertRaises(ZLangError):
            tokenize("2147483648")

    def test_unterminated_string_is_rejected(self):
        with self.assertRaises(ZLangError):
            tokenize('"abc')

    def test_bitwise_operators_are_rejected(self):
        for text in ("1 & 2", "1 | 2"):
            with self.assertRaises(ZLangError):
                tokenize(text)


class ParserTests(unittest.TestCase):
    def test_precedence(self):
        program = parse("int main() { return 1 + 2 * 3; }")
        body = program.functions[0].body.statements[0]
        self.assertEqual(body.value.operator, "+")
        self.assertEqual(body.value.right.operator, "*")

    def test_dangling_else_binds_to_inner_if(self):
        source = "int main() { if (1) if (0) return 1; else return 2; return 0; }"
        program = parse(source)
        outer = program.functions[0].body.statements[0]
        self.assertIsNone(outer.else_branch)
        self.assertEqual(type(outer.then_branch).__name__, "If")
        self.assertIsNotNone(outer.then_branch.else_branch)

    def test_assignment_is_a_statement(self):
        program = parse("int main() { int a; a = 3; return a; }")
        statement = program.functions[0].body.statements[1]
        self.assertEqual(type(statement).__name__, "Assign")

    def test_chained_assignment_is_rejected(self):
        with self.assertRaises(ZLangError):
            parse("int main() { int a; int b; a = b = 1; return 0; }")

    def test_missing_semicolon_is_reported(self):
        with self.assertRaises(ZLangError):
            parse("int main() { return 1 }")

    def test_array_and_global_parsing(self):
        program = parse("int t[4]; byte b[8]; int main() { return 0; }")
        self.assertEqual(program.globals[0].element_count, 4)
        self.assertTrue(program.globals[1].is_byte)
        self.assertEqual(program.globals[1].element_count, 8)

    def test_print_arguments(self):
        program = parse('int main() { print("x", 1, y); return 0; }')
        statement = program.functions[0].body.statements[0]
        self.assertEqual(len(statement.expression.arguments), 3)


class SemanticTests(unittest.TestCase):
    def test_undeclared_name(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return missing; }"))

    def test_duplicate_local(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { int a; int a; return 0; }"))

    def test_call_arity(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int f(int a) { return a; } int main() { return f(); }"))

    def test_undefined_function(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return g(1); }"))

    def test_array_is_not_assignable(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int t[4]; int main() { t = 1; return 0; }"))

    def test_int_scalar_has_no_elements(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int g; int main() { return g[0]; }"))

    def test_slot_limit(self):
        declarations = "\n".join("        int v%d;" % index for index in range(230))
        source = "int main() {\n    while (1) {\n%s\n        return 0;\n    }\n}\n" % declarations
        with self.assertRaises(ZLangError):
            resolve(parse(source))


class CodegenTests(unittest.TestCase):
    def assembly(self, source):
        return generate(resolve(parse(source)))

    def test_pushes_and_pops_balance(self):
        assembly = self.assembly(
            "int main() { int a; a = (1 + 2) * (3 - 4); print(a); return 0; }")
        pushes = sum(1 for line in assembly.splitlines() if "addi sp, sp, -4" in line)
        pops = sum(1 for line in assembly.splitlines() if "addi sp, sp, 4" in line)
        self.assertEqual(pushes, pops)

    def test_byte_index_uses_byte_load(self):
        assembly = self.assembly("byte b[8]; int main() { b[1] = 65; return b[1]; }")
        self.assertIn("sb a0, 0(t0)", assembly)
        self.assertIn("lbu a0, 0(t0)", assembly)

    def test_word_index_scales_by_four(self):
        assembly = self.assembly("int t[4]; int main() { t[2] = 7; return t[2]; }")
        self.assertIn("slli a0, a0, 2", assembly)
        self.assertIn("sw a0, 0(t0)", assembly)

    def test_no_m_extension_mnemonics(self):
        assembly = self.assembly("int main() { return 7 * 3 / 2 % 5; }")
        forbidden = ("mul ", "mulh", "mulhu", "div ", "divu", "rem ", "remu")
        for mnemonic in forbidden:
            self.assertNotIn(mnemonic, assembly)

    def test_loop_labels_are_unique(self):
        assembly = self.assembly(
            "int main() { int i; i = 0; while (i < 3) { i = i + 1; } "
            "while (i < 6) { i = i + 1; } return i; }")
        labels = [line for line in assembly.splitlines() if line.startswith("__z_l")]
        self.assertEqual(len(labels), len(set(labels)))


class ProgramTests(unittest.TestCase):
    def run_program(self, name):
        source = PROGRAMS / (name + ".z")
        expected_path = EXPECT / (name + ".txt")
        with open(expected_path, "r", encoding="utf-8") as handle:
            expected = handle.read()
        result = compile_and_run(str(source), build_dir=str(ROOT / "build" / "tests"))
        self.assertEqual(result["returncode"], 0, result["stderr"].decode("utf-8", "replace"))
        actual = result["stdout"].decode("utf-8", "replace")
        self.assertEqual(actual, expected)

    def test_hello(self):
        self.run_program("hello")

    def test_arithmetic(self):
        self.run_program("arithmetic")

    def test_control_flow(self):
        self.run_program("control")

    def test_arrays(self):
        self.run_program("arrays")

    def test_fibonacci(self):
        self.run_program("fib")

    def test_comments_and_integer_edges(self):
        self.run_program("comments")


class ToolchainTests(unittest.TestCase):
    def test_toolchain_present(self):
        from zlang.driver import require_emulator, tool_path

        self.assertIsNotNone(tool_path("riscv32-unknown-elf-as"))
        self.assertTrue(os.path.isfile(require_emulator()))

    def test_hardcoded_drive_paths_are_gone(self):
        markers = ("D:" + "\\", "C:" + "\\", "D:" + "/", "C:" + "/")
        for path in (ROOT / "zlang", ROOT / "tools"):
            for source in path.glob("*.py"):
                text = source.read_text(encoding="utf-8")
                for marker in markers:
                    self.assertNotIn(marker, text, "%s contains %r" % (source, marker))


if __name__ == "__main__":
    unittest.main(verbosity=2)
