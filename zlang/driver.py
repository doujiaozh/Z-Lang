"""Compilation driver for Z-Lang.

:func:`compile_source` performs the whole front end plus code generation,
:func:`compile_file` writes the assembly to disk, and the toolchain helpers
shell out to the local ``riscv32-unknown-elf`` binutils and to the ``rv32emu``
simulator.

Tool locations can be overridden with the ``ZLANG_RISCV_BIN`` and
``ZLANG_EMULATOR`` environment variables; both are read once at import time.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Sequence

from .errors import ZLangError
from .parser import parse
from .semantic import resolve
from .codegen import generate
from . import ast

#: Suffix of a Z-Lang source file.
Z_SUFFIX = ".z"

#: Suffix of an assembly file.
ASM_SUFFIX = ".s"

#: Directory searched first for the RISC-V binutils, taken from
#: ``ZLANG_RISCV_BIN``.
TOOLCHAIN_BIN = os.environ.get(
    "ZLANG_RISCV_BIN",
    r"D:\Code\.toolchains\riscv32\mingw64\bin",
)

#: Path of the ``rv32emu`` executable, taken from ``ZLANG_EMULATOR``.
EMULATOR = os.environ.get(
    "ZLANG_EMULATOR",
    r"D:\Code\RISC-V-Emu\build\rv32emu.exe",
)

#: Target ISA passed to the assembler.
MARCH = "rv32i"

#: Target ABI passed to the assembler.
MABI = "ilp32"

#: Name used by the linker for the 32 bit little endian RISC-V emulation.
LINK_EMULATION = "elf32lriscv"


def tool_path(name: str) -> Optional[str]:
    """Locate an external tool.

    The search order is the configured toolchain directory, then the ``.exe``
    variant of the same name, then ``PATH``.

    Args:
        name: Tool name such as ``"riscv32-unknown-elf-as"``.

    Returns:
        The full path of the executable, or ``None`` when it is not installed.
    """
    candidate = os.path.join(TOOLCHAIN_BIN, name)
    if os.path.isfile(candidate):
        return candidate
    if not candidate.endswith(".exe") and os.path.isfile(candidate + ".exe"):
        return candidate + ".exe"
    found = shutil.which(name)
    if found:
        return found
    return None


def read_source(path: str) -> str:
    """Read a source or assembly file without newline translation.

    Universal newline mode is disabled so that the exact bytes of a file, in
    particular the assembly produced by another stage, survive a round trip.

    Args:
        path: File to read.

    Returns:
        The file content decoded as UTF-8.
    """
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write_text(path: str, text: str) -> None:
    """Write text as UTF-8 with ``\\n`` line endings, creating directories.

    Args:
        path: Destination file.
        text: Content to write.
    """
    directory = os.path.dirname(os.path.abspath(path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def parse_source(source: str, path: str = "") -> ast.Program:
    """Parse and resolve a source string.

    Args:
        source: Complete source text of one translation unit.
        path: File name reported by diagnostics; empty for anonymous input.

    Returns:
        The resolved program, ready for code generation.

    Raises:
        ZLangError: On any lexical, syntax or semantic error.
    """
    program = parse(source, path)
    return resolve(program, path)


def compile_source(source: str, path: str = "") -> str:
    """Compile a source string to RV32I assembly.

    Args:
        source: Complete source text of one translation unit.
        path: File name reported by diagnostics; empty for anonymous input.

    Returns:
        The complete assembly text, runtime included.

    Raises:
        ZLangError: On any lexical, syntax or semantic error.
    """
    program = parse_source(source, path)
    return generate(program, path)


def compile_file(source_path: str, assembly_path: Optional[str] = None,
                 check: bool = True) -> str:
    """Compile a source file to assembly, optionally verifying with ``as``.

    Args:
        source_path: ``.z`` file to compile.
        assembly_path: Destination assembly file; defaults to the source path
            with an ``.s`` suffix.
        check: When ``True``, the assembly is immediately assembled so that
            syntax errors are reported here rather than at link time.

    Returns:
        The path of the written assembly file.

    Raises:
        ZLangError: On a compilation error or a failed assembler run.
    """
    source = read_source(source_path)
    assembly = compile_source(source, source_path)
    if assembly_path is None:
        base = os.path.splitext(source_path)[0]
        assembly_path = base + ASM_SUFFIX
    write_text(assembly_path, assembly)
    if check:
        assemble_source(assembly_path, os.path.splitext(assembly_path)[0] + ".o")
    return assembly_path


def require_tool(name: str) -> str:
    """Locate a tool and fail loudly when it is missing.

    Args:
        name: Tool name such as ``"riscv32-unknown-elf-as"``.

    Returns:
        The full path of the executable.

    Raises:
        ZLangError: When the tool is not installed.
    """
    path = tool_path(name)
    if path is None:
        raise ZLangError("required tool '%s' was not found" % name)
    return path


def run_tool(command: Sequence[str]) -> "subprocess.CompletedProcess[bytes]":
    """Run an external command and raise on a non zero exit status.

    Args:
        command: Argument vector; ``command[0]`` is the executable.

    Returns:
        The completed process, with captured standard output and error.

    Raises:
        ZLangError: When the command exits with a non zero status; the message
            carries the captured standard error.
    """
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


def assemble_source(assembly_path: str, object_path: Optional[str] = None, march: str = MARCH,
                    mabi: str = MABI) -> str:
    """Assemble a ``.s`` file into a relocatable object.

    Relaxation is disabled so that the emitted instruction sequence is exactly
    the one the generator produced.

    Args:
        assembly_path: Assembly file to assemble.
        object_path: Destination object file; defaults to the assembly path with
            an ``.o`` suffix.
        march: Target ISA, ``rv32i`` by default.
        mabi: Target ABI, ``ilp32`` by default.

    Returns:
        The path of the produced object file.

    Raises:
        ZLangError: When the assembler is missing or rejects the input.
    """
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


def link_object(object_path: str, executable_path: Optional[str] = None,
                draft: Optional[str] = None) -> str:
    """Link an object into a static ELF executable.

    Args:
        object_path: Object file to link.
        executable_path: Destination ELF file; defaults to the object path with
            an ``.elf`` suffix.
        draft: Path of the linker script describing the memory layout.

    Returns:
        The path of the produced ELF file.

    Raises:
        ZLangError: When the linker is missing or rejects the input.
    """
    linker = require_tool("riscv32-unknown-elf-ld")
    if executable_path is None:
        executable_path = os.path.splitext(object_path)[0] + ".elf"
    command = [
        linker,
        "-m",
        LINK_EMULATION,
        "--no-relax",
        "-T",
        draft,
        "-o",
        executable_path,
        object_path,
    ]
    run_tool(command)
    return executable_path


def objcopy_binary(executable_path: str, binary_path: Optional[str] = None) -> str:
    """Flatten an ELF file into a raw memory image.

    Args:
        executable_path: ELF file to convert.
        binary_path: Destination binary; defaults to the ELF path with a ``.bin``
            suffix.

    Returns:
        The path of the produced binary.

    Raises:
        ZLangError: When ``objcopy`` is missing or rejects the input.
    """
    objcopy = require_tool("riscv32-unknown-elf-objcopy")
    if binary_path is None:
        binary_path = os.path.splitext(executable_path)[0] + ".bin"
    command = [objcopy, "-O", "binary", executable_path, binary_path]
    run_tool(command)
    return binary_path


def build_program(source_path: str, output_dir: Optional[str] = None,
                  draft: Optional[str] = None, link: bool = True) -> Dict[str, Optional[str]]:
    """Compile, assemble and link one program.

    Args:
        source_path: ``.z`` file to build.
        output_dir: Directory receiving the artifacts; defaults to the source
            directory.
        draft: Linker script to use; defaults to a generated ``zlang.ld`` inside
            ``output_dir``.
        link: When ``False`` the build stops after assembling, which is enough
            to check that the assembly is valid.

    Returns:
        Mapping with the keys ``source``, ``assembly``, ``object``, ``elf`` and
        ``binary``; the last two are ``None`` when ``link`` is ``False``.

    Raises:
        ZLangError: On a compilation, assembly or link error.
    """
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


def default_linker_script(directory: str) -> str:
    """Write the default linker script into a directory.

    Args:
        directory: Directory that receives ``zlang.ld``.

    Returns:
        The path of the written linker script.
    """
    path = os.path.join(directory, "zlang.ld")
    write_text(path, LINKER_SCRIPT)
    return path


def run_binary(binary_path: str, timeout: int = 60,
               extra: Optional[List[str]] = None) -> "subprocess.CompletedProcess[bytes]":
    """Run a program image on the emulator.

    Args:
        binary_path: Raw ``.bin`` image to execute.
        timeout: Wall clock limit in seconds.
        extra: Optional emulator flags inserted before the image path, for
            example ``["--max-steps", "900000000"]``.

    Returns:
        The completed process; standard output holds whatever the program
        printed.

    Raises:
        subprocess.TimeoutExpired: When the emulator runs longer than
            ``timeout`` seconds.
    """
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


def compile_and_run(source_path: str, build_dir: Optional[str] = None,
                    timeout: int = 60) -> Dict[str, Any]:
    """Build a program, run it on the emulator and return the outcome.

    Args:
        source_path: ``.z`` file to build.
        build_dir: Root build directory; the program is placed in a
            subdirectory named after the source stem. Defaults to a ``build``
            directory next to the source.
        timeout: Wall clock limit in seconds for the emulator run.

    Returns:
        The :func:`build_program` mapping extended with ``stdout``, ``stderr``
        and ``returncode``.
    """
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
