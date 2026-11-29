"""Compilation driver for Z-Lang.

compile_source performs the whole front end plus code generation, compile_file
writes the assembly to disk, and the toolchain helpers shell out to the local
riscv32-unknown-elf binutils.
"""

import os
import shutil
import subprocess

from .errors import ZLangError
from .parser import parse
from .semantic import resolve
from .codegen import generate
from . import ast

Z_SUFFIX = ".z"

ASM_SUFFIX = ".s"

TOOLCHAIN_BIN = os.environ.get(
    "ZLANG_RISCV_BIN",
    r"D:\Code\.toolchains\riscv32\mingw64\bin",
)

EMULATOR = os.environ.get(
    "ZLANG_EMULATOR",
    r"D:\Code\RISC-V-Emu\build\rv32emu.exe",
)

MARCH = "rv32i"

MABI = "ilp32"

TOOL_PREFIX = "riscv32-unknown-elf-"

FALLBACK_PREFIXES = ("riscv64-unknown-elf-", "riscv-none-elf-")


def tool_path(name):
    candidate = os.path.join(TOOLCHAIN_BIN, name)
    if os.path.isfile(candidate):
        return candidate
    if not candidate.endswith(".exe") and os.path.isfile(candidate + ".exe"):
        return candidate + ".exe"
    found = shutil.which(name)
    if found:
        return found
    if name.startswith(TOOL_PREFIX):
        suffix = name[len(TOOL_PREFIX):]
        for prefix in FALLBACK_PREFIXES:
            found = shutil.which(prefix + suffix)
            if found:
                return found
    return None


def read_source(path):
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write_text(path, text):
    directory = os.path.dirname(os.path.abspath(path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def parse_source(source, path=""):
    program = parse(source, path)
    return resolve(program, path)


def compile_source(source, path=""):
    program = parse_source(source, path)
    return generate(program, path)


def compile_file(source_path, assembly_path=None, check=True):
    source = read_source(source_path)
    assembly = compile_source(source, source_path)
    if assembly_path is None:
        base = os.path.splitext(source_path)[0]
        assembly_path = base + ASM_SUFFIX
    write_text(assembly_path, assembly)
    if check:
        assemble_source(assembly_path, os.path.splitext(assembly_path)[0] + ".o")
    return assembly_path


def require_tool(name):
    path = tool_path(name)
    if path is None:
        raise ZLangError("required tool '%s' was not found" % name)
    return path


def run_tool(command):
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if completed.returncode != 0:
        raise ZLangError(
            "command failed (%d): %s\n%s"
            % (
                completed.returncode,
                " ".join(command),
                completed.stderr.decode("utf-8", errors="replace"),
            )
        )
    return completed


def assemble_source(assembly_path, object_path=None, march=MARCH, mabi=MABI):
    assembler = require_tool("riscv32-unknown-elf-as")
    if object_path is None:
        object_path = os.path.splitext(assembly_path)[0] + ".o"
    command = [
        assembler,
        "-march=" + march,
        "-mabi=" + mabi,
        "-mno-relax",
        "-o",
        object_path,
        assembly_path,
    ]
    run_tool(command)
    return object_path


def link_object(object_path, executable_path=None, draft=None):
    linker = require_tool("riscv32-unknown-elf-ld")
    if executable_path is None:
        executable_path = os.path.splitext(object_path)[0] + ".elf"
    command = [
        linker,
        "-m",
        "elf32lriscv",
        "--no-relax",
        "-T",
        draft,
        "-o",
        executable_path,
        object_path,
    ]
    run_tool(command)
    return executable_path


def objcopy_binary(executable_path, binary_path=None):
    objcopy = require_tool("riscv32-unknown-elf-objcopy")
    if binary_path is None:
        binary_path = os.path.splitext(executable_path)[0] + ".bin"
    command = [objcopy, "-O", "binary", executable_path, binary_path]
    run_tool(command)
    return binary_path


def build_program(source_path, output_dir=None, draft=None, link=True):
    if output_dir is None:
        output_dir = os.path.dirname(os.path.abspath(source_path))
    stem = os.path.splitext(os.path.basename(source_path))[0]
    assembly_path = os.path.join(output_dir, stem + ASM_SUFFIX)
    object_path = os.path.join(output_dir, stem + ".o")
    elf_path = os.path.join(output_dir, stem + ".elf")
    binary_path = os.path.join(output_dir, stem + ".bin")
    compile_file(source_path, assembly_path, check=False)
    assemble_source(assembly_path, object_path)
    result = {
        "source": source_path,
        "assembly": assembly_path,
        "object": object_path,
        "elf": None,
        "binary": None,
    }
    if not link:
        return result
    if draft is None:
        draft = default_linker_script(output_dir)
    link_object(object_path, elf_path, draft)
    objcopy_binary(elf_path, binary_path)
    result["elf"] = elf_path
    result["binary"] = binary_path
    return result


LINKER_SCRIPT = """\
OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS
{
    . = 0x00000000;
    .text : {
        *(.text)
        *(.text.*)
    }
    . = ALIGN(4);
    .rodata : {
        *(.rodata)
        *(.rodata.*)
    }
    . = ALIGN(4);
    .data : {
        *(.data)
        *(.data.*)
    }
    . = ALIGN(4);
    .bss : {
        *(.bss)
        *(.bss.*)
        *(COMMON)
    }
}
"""


def default_linker_script(directory):
    path = os.path.join(directory, "zlang.ld")
    write_text(path, LINKER_SCRIPT)
    return path


def run_binary(binary_path, timeout=60, extra=None):
    command = [EMULATOR]
    if extra:
        command.extend(extra)
    command.append(binary_path)
    return subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def compile_and_run(source_path, build_dir=None, timeout=60):
    if build_dir is None:
        build_dir = os.path.join(os.path.dirname(os.path.abspath(source_path)), "build")
    stem = os.path.splitext(os.path.basename(source_path))[0]
    target_dir = os.path.join(build_dir, stem)
    if not os.path.isdir(target_dir):
        os.makedirs(target_dir)
    result = build_program(source_path, target_dir)
    completed = run_binary(result["binary"], timeout=timeout)
    result["stdout"] = completed.stdout
    result["stderr"] = completed.stderr
    result["returncode"] = completed.returncode
    return result
