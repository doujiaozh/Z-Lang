"""Command line entry point for the Z-Lang stage one compiler.

The command implements the four modes a developer normally needs: dump the
token stream, dump the syntax tree, stop after emitting assembly, or build and
optionally run a program image on the emulator.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Optional, Sequence

from .driver import (
    compile_source,
    build_program,
    run_binary,
    read_source,
    write_text,
)
from .errors import ZLangError

#: Version string reported by ``--version``.
VERSION = "1.0.0"

#: Exit code returned for a compilation error.
EXIT_COMPILE_ERROR = 1

#: Exit code returned for a usage error such as a missing input file.
EXIT_USAGE_ERROR = 2


def build_argument_parser() -> argparse.ArgumentParser:
    """Create the argument parser.

    Returns:
        A parser accepting the compiler command line options.
    """
    parser = argparse.ArgumentParser(
        prog="zlang",
        description="Z-Lang stage one compiler targeting RISC-V RV32I",
    )
    parser.add_argument("source", nargs="?", help="input .z source file")
    parser.add_argument("-o", "--output", help="output assembly file")
    parser.add_argument("-S", "--assembly-only", action="store_true",
                        help="emit assembly and stop")
    parser.add_argument("--build-dir", help="directory for object, elf and binary output")
    parser.add_argument("--run", action="store_true", help="run the produced binary on rv32emu")
    parser.add_argument("--timeout", type=int, default=60, help="emulator timeout in seconds")
    parser.add_argument("--tokens", action="store_true", help="dump the token stream")
    parser.add_argument("--ast", action="store_true", help="dump the syntax tree")
    parser.add_argument("--version", action="store_true", help="print the compiler version")
    return parser


def dump_tokens(source: str, path: str) -> None:
    """Print the token stream of a source string.

    Args:
        source: Complete source text.
        path: File name reported by diagnostics.
    """
    from .lexer import tokenize

    for token in tokenize(source, path):
        print("%4d:%-4d %-8s %r" % (token.line, token.column, token.kind, token.value))


def dump_ast(source: str, path: str) -> None:
    """Print an indented syntax tree of a source string.

    Only the syntax tree is built, so the dump works even for programs that
    would fail semantic analysis.

    Args:
        source: Complete source text.
        path: File name reported by diagnostics.
    """
    from .parser import parse

    program = parse(source, path)

    def walk(node: object, depth: int) -> None:
        """Print one node and recurse into its children.

        Args:
            node: Node to print.
            depth: Current indentation depth.
        """
        indent = "  " * depth
        if hasattr(node, "name"):
            print("%s%s %s" % (indent, type(node).__name__, node.name))
        else:
            print("%s%s" % (indent, type(node).__name__))
        for child in node.children():
            walk(child, depth + 1)

    walk(program, 0)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the compiler command line.

    Args:
        argv: Argument list without the program name; ``None`` means
            ``sys.argv[1:]``.

    Returns:
        The process exit code: ``0`` on success, ``EXIT_COMPILE_ERROR`` when the
        program is rejected, ``EXIT_USAGE_ERROR`` on a bad command line, and the
        program's own exit status when ``--run`` is used.
    """
    arguments = build_argument_parser().parse_args(argv)
    if arguments.version:
        print("zlang %s (stage one, RV32I)" % VERSION)
        return 0
    if not arguments.source:
        print("zlang: no input file", file=sys.stderr)
        return EXIT_USAGE_ERROR
    if not os.path.isfile(arguments.source):
        print("zlang: cannot open '%s'" % arguments.source, file=sys.stderr)
        return EXIT_USAGE_ERROR
    try:
        source = read_source(arguments.source)
        if arguments.tokens:
            dump_tokens(source, arguments.source)
            return 0
        if arguments.ast:
            dump_ast(source, arguments.source)
            return 0
        assembly = compile_source(source, arguments.source)
        # ``-o`` alone means "assembly file"; combined with ``--build-dir`` the
        # build directory wins and ``-o`` is ignored.
        if arguments.assembly_only or (arguments.output and not arguments.build_dir):
            target = arguments.output
            if target is None:
                target = os.path.splitext(arguments.source)[0] + ".s"
            write_text(target, assembly)
            print("zlang: wrote %s" % target)
            return 0
        build_dir = arguments.build_dir
        if build_dir is None:
            build_dir = os.path.join(os.path.dirname(os.path.abspath(arguments.source)),
                                     "build")
        if not os.path.isdir(build_dir):
            os.makedirs(build_dir)
        result = build_program(arguments.source, build_dir)
        print("zlang: assembly %s" % result["assembly"])
        print("zlang: object   %s" % result["object"])
        print("zlang: elf      %s" % result["elf"])
        print("zlang: binary   %s" % result["binary"])
        if arguments.run:
            completed = run_binary(result["binary"], timeout=arguments.timeout)
            sys.stdout.write(completed.stdout.decode("utf-8", errors="replace"))
            sys.stderr.write(completed.stderr.decode("utf-8", errors="replace"))
            return completed.returncode
        return 0
    except ZLangError as error:
        print("zlang: " + error.render(), file=sys.stderr)
        return EXIT_COMPILE_ERROR


if __name__ == "__main__":
    sys.exit(main())
