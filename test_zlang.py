import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from zlang import ZLangError
from zlang.codegen import generate
from zlang.driver import (
    assemble_source,
    compile_source,
    build_program,
    default_linker_script,
    emulator_command,
    link_object,
    objcopy_binary,
    read_source,
    write_text,
)
from zlang.lexer import tokenize
from zlang.parser import parse
from zlang.semantic import resolve

PROGRAMS = ROOT / "tests" / "programs"
EXPECTED = ROOT / "tests" / "expected"
BUILD = ROOT / "build" / "test_zlang"
COMPILER_SOURCE = ROOT / "src" / "zcc.z"
MAX_STEPS = "900000000"


def ensure(path):
    if not path.is_dir():
        path.mkdir(parents=True)
    return path


def emulator_run(binary, stdin_path=None, steps="400000000"):
    command = emulator_command() + ["--max-steps", steps]
    if stdin_path is not None:
        command.extend(["--input", str(stdin_path)])
    command.append(str(binary))
    return subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=3600,
    )


def assemble_and_link(assembly_path, directory, stem, march="rv32i"):
    ensure(directory)
    object_path = directory / (stem + ".o")
    elf_path = directory / (stem + ".elf")
    binary_path = directory / (stem + ".bin")
    assemble_source(str(assembly_path), str(object_path), march=march)
    script = default_linker_script(str(directory))
    link_object(str(object_path), str(elf_path), script)
    objcopy_binary(str(elf_path), str(binary_path))
    return binary_path


class LexerTest(unittest.TestCase):
    def test_keywords(self):
        tokens = tokenize("int byte if else while return break continue print putc getc exit")
        self.assertEqual([token.kind for token in tokens[:-1]], ["keyword"] * 12)

    def test_identifier_and_number(self):
        tokens = tokenize("value_1 0 4096")
        self.assertEqual([token.kind for token in tokens[:-1]], ["ident", "number", "number"])
        self.assertEqual([token.value for token in tokens[:-1]], ["value_1", 0, 4096])

    def test_operator_table(self):
        tokens = tokenize("= ( ) { } [ ] ; , + - * / % ! < <= > >= == != && ||")
        values = [token.value for token in tokens[:-1]]
        self.assertEqual(
            values,
            ["=", "(", ")", "{", "}", "[", "]", ";", ",", "+", "-", "*", "/", "%", "!",
             "<", "<=", ">", ">=", "==", "!=", "&&", "||"],
        )

    def test_character_escapes(self):
        tokens = tokenize(r"'a' '\n' '\t' '\0' '\\'")
        values = [token.value for token in tokens[:-1]]
        self.assertEqual(values, [97, 10, 9, 0, 92])

    def test_string_span_excludes_quotes(self):
        tokens = tokenize('"abc"')
        self.assertEqual(tokens[0].kind, "string")
        self.assertEqual(tokens[0].value, "abc")

    def test_line_and_column(self):
        tokens = tokenize("int a;\n  int b;")
        target = [token for token in tokens if token.value == "b"][0]
        self.assertEqual((target.line, target.column), (2, 7))

    def test_line_comments_produce_no_token(self):
        plain = tokenize("int a;\nint b;\nreturn a;")
        annotated = tokenize("// leading\nint a; // trailing\n/* block */ int b;\n"
                             "/* multi\n   line */ return a; // done\n")
        self.assertEqual([token.kind for token in plain],
                         [token.kind for token in annotated])
        self.assertEqual([token.value for token in plain],
                         [token.value for token in annotated])

    def test_comment_does_not_shift_positions(self):
        tokens = tokenize("/* two\n   lines */\nint b;")
        target = [token for token in tokens if token.value == "b"][0]
        self.assertEqual((target.line, target.column), (3, 5))

    def test_slash_inside_strings_and_characters_is_not_a_comment(self):
        tokens = tokenize(r'"a//b" "c/*d" 7 / 2')
        self.assertEqual(tokens[0].value, "a//b")
        self.assertEqual(tokens[1].value, "c/*d")
        self.assertEqual(tokens[3].value, "/")

    def test_unterminated_block_comment_is_rejected(self):
        with self.assertRaises(ZLangError):
            tokenize("int a; /* no end")

    def test_comments_do_not_change_the_assembly(self):
        plain = compile_source("int main() { return 1 + 2; }")
        annotated = compile_source("// header\nint main() { /* body */ return 1 + 2; } // eof\n")
        self.assertEqual(plain, annotated)

    def test_bitwise_rejected(self):
        for source in ("1 & 2", "1 | 2"):
            with self.assertRaises(ZLangError):
                tokenize(source)

    def test_unterminated_constructs(self):
        for source in ('"abc', "'a", "2147483648"):
            with self.assertRaises(ZLangError):
                tokenize(source)


class ParserTest(unittest.TestCase):
    def test_arithmetic_precedence(self):
        program = parse("int main() { return 1 + 2 * 3; }")
        value = program.functions[0].body.statements[0].value
        self.assertEqual(value.operator, "+")
        self.assertEqual(value.right.operator, "*")

    def test_comparison_binds_tighter_than_and(self):
        program = parse("int main() { return 1 < 2 && 3 < 4; }")
        value = program.functions[0].body.statements[0].value
        self.assertEqual(value.operator, "&&")
        self.assertEqual(value.left.operator, "<")

    def test_right_associative_unary(self):
        program = parse("int main() { return - - 3; }")
        value = program.functions[0].body.statements[0].value
        self.assertEqual(value.operator, "-")
        self.assertEqual(value.operand.operator, "-")

    def test_dangling_else(self):
        source = "int main() { if (1) if (2) return 1; else return 2; return 0; }"
        outer = parse(source).functions[0].body.statements[0]
        self.assertIsNone(outer.else_branch)
        self.assertIsNotNone(outer.then_branch.else_branch)

    def test_globals_and_arrays(self):
        program = parse("int g = 5; int t[4]; byte b[8]; int main() { return 0; }")
        self.assertEqual(program.globals[0].initializer, 5)
        self.assertEqual(program.globals[1].element_count, 4)
        self.assertTrue(program.globals[2].is_byte)

    def test_chained_assignment_rejected(self):
        with self.assertRaises(ZLangError):
            parse("int main() { int a; int b; a = b = 1; return 0; }")

    def test_missing_semicolon(self):
        with self.assertRaises(ZLangError):
            parse("int main() { return 1 }")

    def test_call_and_index(self):
        program = parse("int f(int a) { return a; } int main() { return f(1) + 2; }")
        value = program.functions[1].body.statements[0].value
        self.assertEqual(value.left.name, "f")
        self.assertEqual(len(value.left.arguments), 1)

    def test_deep_nesting_is_rejected_not_crashed(self):
        body = "{" * 400 + "}" * 400
        with self.assertRaises(ZLangError):
            resolve(parse("int main() %s" % body))

    def test_long_expression_chain_is_bounded(self):
        terms = " + ".join(["1"] * 400)
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return %s; }" % terms))


class SemanticTest(unittest.TestCase):
    def test_undeclared_identifier(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return missing; }"))

    def test_duplicate_local_in_same_block(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { int a; int a; return 0; }"))

    def test_shadowing_across_blocks_allowed(self):
        resolve(parse("int main() { int a; { int a; a = 1; } return 0; }"))

    def test_call_arity_mismatch(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int f(int a) { return a; } int main() { return f(); }"))

    def test_undefined_function(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int main() { return g(1); }"))

    def test_array_assignment_rejected(self):
        with self.assertRaises(ZLangError):
            resolve(parse("int t[4]; int main() { t = 1; return 0; }"))

    def test_int_scalar_has_no_elements(self):
        for source in ("int g; int main() { return g[0]; }",
                       "int main() { int v; v[1] = 2; return 0; }"):
            with self.assertRaises(ZLangError):
                resolve(parse(source))

    def test_byte_scalar_is_a_pointer(self):
        resolve(parse("byte b[4]; int main() { return b[1]; }"))
        resolve(parse("int f(byte p) { return p[0]; } int main() { return 0; }"))

    def test_local_slot_limit(self):
        body = "\n".join("        int v%d;" % index for index in range(230))
        source = "int main() {\n    while (1) {\n%s\n        return 0;\n    }\n}\n" % body
        with self.assertRaises(ZLangError):
            resolve(parse(source))

    def test_unknown_override_is_rejected(self):
        with self.assertRaises(ZLangError):
            compile_source("int main() { return 0; }", overrides={"nope": 1})

    def test_array_override_is_rejected(self):
        with self.assertRaises(ZLangError):
            compile_source("int t[2]; int main() { return 0; }", overrides={"t": 1})


class CodegenTest(unittest.TestCase):
    def assembly(self, source):
        return generate(resolve(parse(source)))

    def test_stack_balance(self):
        text = self.assembly("int main() { int a; a = (1 + 2) * (3 - 4); return a; }")
        pushes = text.count("addi sp, sp, -4")
        pops = text.count("addi sp, sp, 4")
        self.assertEqual(pushes, pops)

    def test_byte_array_uses_byte_access(self):
        text = self.assembly("byte b[8]; int main() { b[1] = 65; return b[1]; }")
        self.assertIn("sb a0, 0(t0)", text)
        self.assertIn("lbu a0, 0(t0)", text)

    def test_word_array_scales_index(self):
        text = self.assembly("int t[4]; int main() { t[2] = 7; return t[2]; }")
        self.assertIn("slli a0, a0, 2", text)

    def test_no_m_extension(self):
        text = self.assembly("int main() { return 7 * 3 / 2 % 5; }")
        for mnemonic in ("mul ", "mulh", "div ", "divu", "rem ", "remu"):
            self.assertNotIn(mnemonic, text)

    def test_runtime_is_embedded(self):
        text = self.assembly("int main() { return 0; }")
        for symbol in ("_start", "__z_putc", "__z_print_int", "__z_div", "__z_rem"):
            self.assertIn(symbol, text)

    def test_labels_unique(self):
        text = self.assembly(
            "int main() { int i; i = 0; while (i < 3) { i = i + 1; } "
            "while (i < 6) { i = i + 1; } return i; }")
        labels = [line[:-1] for line in text.splitlines() if line.startswith("__z_l")]
        self.assertEqual(len(labels), len(set(labels)))


class ProgramTest(unittest.TestCase):
    def check(self, name):
        source = PROGRAMS / (name + ".z")
        expected = (EXPECTED / (name + ".txt")).read_text(encoding="utf-8")
        directory = ensure(BUILD / "programs" / name)
        built = build_program(str(source), str(directory))
        completed = emulator_run(built["binary"])
        self.assertEqual(completed.returncode, 0,
                         completed.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(completed.stdout.decode("utf-8", errors="replace"), expected)

    def test_hello(self):
        self.check("hello")

    def test_arithmetic(self):
        self.check("arithmetic")

    def test_control(self):
        self.check("control")

    def test_arrays(self):
        self.check("arrays")

    def test_fibonacci(self):
        self.check("fib")

    def test_features(self):
        self.check("features")

    def test_comments_and_integer_edges(self):
        self.check("comments")


class MExtensionTest(unittest.TestCase):
    def build(self, m_ext):
        directory = ensure(BUILD / ("m_ext_" + ("on" if m_ext else "off")))
        built = build_program(str(PROGRAMS / "m_ext.z"), str(directory), m_ext=m_ext)
        return built

    def test_default_uses_runtime_helpers(self):
        source = read_source(str(PROGRAMS / "m_ext.z"))
        text = compile_source(source, "m_ext.z", m_ext=False)
        self.assertNotIn("mul a0", text)
        self.assertNotIn("div a0", text)
        self.assertIn("call __z_mul", text)
        self.assertIn("call __z_div", text)
        self.assertIn("call __z_rem", text)

    def test_m_ext_emits_hardware_instructions(self):
        source = read_source(str(PROGRAMS / "m_ext.z"))
        text = compile_source(source, "m_ext.z", m_ext=True)
        self.assertIn("mul a0, t0, a0", text)
        self.assertIn("div a0, t0, a0", text)
        self.assertIn("rem a0, t0, a0", text)
        self.assertNotIn("call __z_mul", text)
        self.assertNotIn("call __z_div", text)
        self.assertNotIn("call __z_rem", text)

    def test_m_ext_program_output(self):
        built = self.build(True)
        completed = emulator_run(built["binary"])
        expected = (EXPECTED / "m_ext.txt").read_text(encoding="utf-8")
        self.assertEqual(completed.returncode, 0,
                         completed.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(completed.stdout.decode("utf-8", errors="replace"), expected)

    def test_default_program_output_matches(self):
        built = self.build(False)
        completed = emulator_run(built["binary"])
        expected = (EXPECTED / "m_ext.txt").read_text(encoding="utf-8")
        self.assertEqual(completed.returncode, 0,
                         completed.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(completed.stdout.decode("utf-8", errors="replace"), expected)

    def test_division_by_zero_is_guarded(self):
        source = read_source(str(PROGRAMS / "m_ext.z"))
        text = compile_source(source, "m_ext.z", m_ext=True)
        self.assertIn("__z_mdiv_zero_", text)
        self.assertIn("__z_mrem_zero_", text)

    def test_divide_by_zero_returns_zero_on_both_paths(self):
        expected = "div0=0\nrem0=0\nmul0=0\n"
        for m_ext in (False, True):
            directory = ensure(BUILD / ("m_ext_zero_" + ("on" if m_ext else "off")))
            built = build_program(str(PROGRAMS / "m_ext_zero.z"), str(directory),
                                  m_ext=m_ext)
            completed = emulator_run(built["binary"])
            self.assertEqual(completed.returncode, 0,
                             completed.stderr.decode("utf-8", errors="replace"))
            self.assertEqual(completed.stdout.decode("utf-8", errors="replace"), expected)

    def test_cli_flag_accepted(self):
        from zlang.cli import build_argument_parser

        parser = build_argument_parser()
        default = parser.parse_args(["input.z"])
        self.assertFalse(default.m_ext)
        enabled = parser.parse_args(["input.z", "--m-ext"])
        self.assertTrue(enabled.m_ext)
        short = parser.parse_args(["input.z", "-m"])
        self.assertTrue(short.m_ext)


class SelfHostedMExtensionTest(unittest.TestCase):
    """The bootstrap compiler has to make the same decisions as stage one.

    The M extension switch lives in the stage two source as the global
    ``zcc_m_ext``; stage one bakes the value in with ``--set``.  The interesting
    property is not that both compile something, it is that both emit the same
    bytes for the same program.
    """

    @classmethod
    def setUpClass(cls):
        cls.work = ensure(BUILD / "self_hosted_m_ext")
        cls.stage1 = build_program(str(COMPILER_SOURCE),
                                   str(ensure(cls.work / "stage1")))
        cls.m_compiler = build_program(str(COMPILER_SOURCE),
                                       str(ensure(cls.work / "stage1_m")),
                                       overrides={"zcc_m_ext": 1})

    def produce(self, label, flag, source, extra_steps=MAX_STEPS):
        directory = ensure(self.work / label)
        stage1 = build_program(str(COMPILER_SOURCE), str(ensure(directory / "stage1")),
                               overrides={"zcc_m_ext": flag})
        completed = emulator_run(stage1["binary"], source, extra_steps)
        assembly = completed.stdout.decode("utf-8", errors="replace")
        assembly_path = directory / "out.s"
        write_text(str(assembly_path), assembly)
        march = "rv32im" if flag == 1 else "rv32i"
        binary = assemble_and_link(assembly_path, directory, "out", march=march)
        run = emulator_run(binary, steps="400000000")
        return completed, assembly, run

    def test_stage_two_default_keeps_rv32i(self):
        completed, assembly, run = self.produce("default", 0, PROGRAMS / "m_ext.z")
        self.assertEqual(completed.returncode, 0)
        self.assertIn("call __z_mul", assembly)
        self.assertNotIn("mul a0, t0, a0", assembly)
        self.assertNotIn("div a0, t0, a0", assembly)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stdout.decode("utf-8", errors="replace"),
                         (EXPECTED / "m_ext.txt").read_text(encoding="utf-8"))

    def test_stage_two_m_ext_emits_hardware_ops(self):
        completed, assembly, run = self.produce("m_ext", 1, PROGRAMS / "m_ext.z")
        self.assertEqual(completed.returncode, 0)
        self.assertIn("mul a0, t0, a0", assembly)
        self.assertIn("div a0, t0, a0", assembly)
        self.assertIn("rem a0, t0, a0", assembly)
        self.assertIn("__z_mdiv_zero_", assembly)
        self.assertNotIn("call __z_mul", assembly)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stdout.decode("utf-8", errors="replace"),
                         (EXPECTED / "m_ext.txt").read_text(encoding="utf-8"))

    def test_stage_two_m_ext_handles_divide_by_zero(self):
        completed, assembly, run = self.produce("m_ext_zero", 1, PROGRAMS / "m_ext_zero.z")
        self.assertEqual(completed.returncode, 0)
        self.assertIn("mul a0, t0, a0", assembly)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stdout.decode("utf-8", errors="replace"),
                         "div0=0\nrem0=0\nmul0=0\n")

    def test_stage_two_matches_stage_one_in_both_modes(self):
        compilers = {0: self.stage1, 1: self.m_compiler}
        for name in ("hello", "arithmetic", "control", "arrays", "fib", "features",
                     "comments", "m_ext", "m_ext_zero"):
            source = PROGRAMS / (name + ".z")
            for flag, m_ext in ((0, False), (1, True)):
                expected = compile_source(read_source(str(source)), str(source),
                                          m_ext=m_ext)
                completed = emulator_run(compilers[flag]["binary"], source)
                self.assertEqual(completed.returncode, 0, name)
                self.assertEqual(completed.stdout.decode("utf-8", errors="replace"),
                                 expected, "%s (m_ext=%d)" % (name, flag))


class BootstrapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = ensure(BUILD / "bootstrap")
        cls.stage1 = build_program(str(COMPILER_SOURCE), str(ensure(cls.work / "stage1")))
        self_out = cls.work / "zcc_self.s"
        completed = emulator_run(cls.stage1["binary"], COMPILER_SOURCE, MAX_STEPS)
        write_text(str(self_out), completed.stdout.decode("utf-8", errors="replace"))
        cls.self_output = self_out
        cls.self_returncode = completed.returncode

    def test_self_compile_succeeds(self):
        self.assertEqual(self.self_returncode, 0)

    def test_self_compile_matches_stage_one(self):
        reference = read_source(str(self.stage1["assembly"]))
        produced = read_source(str(self.self_output))
        self.assertEqual(len(reference), len(produced))
        self.assertEqual(reference, produced)

    def test_stage_two_compiles_fib(self):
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

    def test_stage_two_binary_matches_expected_output(self):
        stage2 = assemble_and_link(
            self.self_output, ensure(self.work / "stage2"), "zcc2")
        produced = self.work / "fib_by_stage2.s"
        if not produced.is_file():
            step = emulator_run(stage2, PROGRAMS / "fib.z", MAX_STEPS)
            write_text(str(produced), step.stdout.decode("utf-8", errors="replace"))
        binary = assemble_and_link(produced, ensure(self.work / "fib2"), "fib2")
        completed = emulator_run(binary)
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.decode("utf-8", errors="replace"),
                         "fib(10)=55\n")


class BootstrapMExtensionTest(unittest.TestCase):
    """The M extension fixed point: a compiler that emits ``mul``/``div``/``rem``
    has to compile its own source to exactly the bytes stage one emits with ``-m``.
    Anything less means the two code generators disagree about something.
    """

    def test_m_extension_self_compile_matches_stage_one(self):
        work = ensure(BUILD / "bootstrap_m")
        stage1 = build_program(str(COMPILER_SOURCE), str(ensure(work / "stage1")),
                               overrides={"zcc_m_ext": 1})
        completed = emulator_run(stage1["binary"], COMPILER_SOURCE, MAX_STEPS)
        self.assertEqual(completed.returncode, 0)
        produced = completed.stdout.decode("utf-8", errors="replace")
        self.assertIn("mul a0, t0, a0", produced)
        self.assertIn("div a0, t0, a0", produced)
        reference = compile_source(read_source(str(COMPILER_SOURCE)),
                                   str(COMPILER_SOURCE), m_ext=True)
        self.assertEqual(len(reference), len(produced))
        self.assertEqual(reference, produced)


if __name__ == "__main__":
    unittest.main(verbosity=2)
