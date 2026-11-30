"""Command line entry point for the Z-Lang stage one compiler."""

import argparse
import os
import sys

from .driver import (
    compile_source,
    build_program,
    run_binary,
    read_source,
    write_text,
)
from .errors import ZLangError


def build_argument_parser():
    parser = argparse.ArgumentParser(
        prog="zlang",
        description="Z-Lang stage one compiler targeting RISC-V RV32I with optional M extension",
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
    parser.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                        help="override an integer global initializer, repeatable")
    parser.add_argument("-m", "--m-ext", action="store_true",
                        help="target a CPU with the RISC-V M extension (hardware multiply and divide)")
    return parser


def parse_overrides(items):
    values = {}
    for item in items:
        if "=" not in item:
            raise SystemExit("zlang: --set expects NAME=VALUE, got '%s'" % item)
        name, _, raw = item.partition("=")
        name = name.strip()
        raw = raw.strip()
        if not name:
            raise SystemExit("zlang: --set needs a global name")
        try:
            values[name] = int(raw, 0)
        except ValueError:
            raise SystemExit("zlang: --set value for '%s' is not an integer" % name)
    return values


def dump_tokens(source, path):
    from .lexer import tokenize

    for token in tokenize(source, path):
        print("%4d:%-4d %-8s %r" % (token.line, token.column, token.kind, token.value))


def dump_ast(source, path):
    from .parser import parse

    program = parse(source, path)

    def walk(node, depth):
        indent = "  " * depth
        if hasattr(node, "name"):
            print("%s%s %s" % (indent, type(node).__name__, node.name))
        else:
            print("%s%s" % (indent, type(node).__name__))
        for child in node.children():
            walk(child, depth + 1)

    walk(program, 0)


def main(argv=None):
    arguments = build_argument_parser().parse_args(argv)
    if arguments.version:
        print("zlang 1.0.0 (stage one, RV32I)")
        return 0
    if not arguments.source:
        print("zlang: no input file", file=sys.stderr)
        return 2
    if not os.path.isfile(arguments.source):
        print("zlang: cannot open '%s'" % arguments.source, file=sys.stderr)
        return 2
    try:
        source = read_source(arguments.source)
        if arguments.tokens:
            dump_tokens(source, arguments.source)
            return 0
        if arguments.ast:
            dump_ast(source, arguments.source)
            return 0
        m_ext = bool(getattr(arguments, "m_ext", False))
        overrides = parse_overrides(arguments.set)
        assembly = compile_source(source, arguments.source, m_ext=m_ext,
                                  overrides=overrides)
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
        result = build_program(arguments.source, build_dir, m_ext=m_ext,
                               overrides=overrides)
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
        return 1


if __name__ == "__main__":
    sys.exit(main())
