"""Compilation driver for Z-Lang.

This module is the only place in the project that knows how to locate external
programs, and it never assumes a particular machine layout.  A tool is looked
up in the following order:

1. ``RISCV_TOOLCHAIN_PATH`` -- the toolchain root directory (its ``bin``
   subdirectory is searched as well);
2. ``ZLANG_RISCV_BIN`` -- legacy alias for a toolchain ``bin`` directory;
3. ``PATH`` -- via :func:`shutil.which`, including the well known GNU
   tool prefixes (``riscv64-unknown-elf-``, ``riscv-none-elf-``, ...).

The RISC-V emulator is resolved from ``ZLANG_EMULATOR`` and then from ``PATH``.
When a program cannot be found, :class:`ToolNotFoundError` is raised with a
message that names the environment variables able to fix the problem.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import List, Mapping, Optional, Sequence, Tuple, TypedDict, Union

from .errors import ToolNotFoundError, ZLangError
from .parser import parse
from .semantic import resolve
from .codegen import generate
from . import ast

PathLike = Union[str, "os.PathLike[str]"]

Z_SUFFIX = ".z"

ASM_SUFFIX = ".s"

OBJ_SUFFIX = ".o"

ELF_SUFFIX = ".elf"

BIN_SUFFIX = ".bin"

LINKER_SCRIPT_NAME = "zlang.ld"

MARCH = "rv32i"
MARCH_M_EXT = "rv32im"

MABI = "ilp32"

TARGET_PREFIX = "riscv32-unknown-elf-"

TOOL_PREFIX = TARGET_PREFIX

FALLBACK_PREFIXES: Tuple[str, ...] = (
    "riscv64-unknown-elf-",
    "riscv-none-elf-",
    "riscv32-elf-",
)

TOOLCHAIN_PATH_ENV = "RISCV_TOOLCHAIN_PATH"

LEGACY_TOOLCHAIN_BIN_ENV = "ZLANG_RISCV_BIN"

EMULATOR_ENV = "ZLANG_EMULATOR"

EMULATOR_NAMES: Tuple[str, ...] = ("rv32emu", "rv32emu.exe", "riscv32-emu")


class BuildResult(TypedDict):
    """Artifacts produced by :func:`build_program`."""

    source: str
    assembly: str
    object: str
    elf: Optional[str]
    binary: Optional[str]


class RunResult(BuildResult):
    """A :class:`BuildResult` extended with the emulator run of the binary."""

    stdout: bytes
    stderr: bytes
    returncode: int


def _expand(raw: str) -> str:
    """Expand ``~`` and environment references and return an absolute path."""
    expanded = os.path.expanduser(os.path.expandvars(raw.strip().strip('"')))
    return os.path.abspath(expanded)


def toolchain_search_path() -> List[str]:
    """Return every directory that may hold the RISC-V binutils, in order.

    ``RISCV_TOOLCHAIN_PATH`` is treated as a toolchain root, so both the root
    itself and its ``bin`` subdirectory are returned.  ``ZLANG_RISCV_BIN`` is
    kept as a legacy alias for a directory that already points at ``bin``.
    """
    directories: List[str] = []
    for variable in (TOOLCHAIN_PATH_ENV, LEGACY_TOOLCHAIN_BIN_ENV):
        raw = os.environ.get(variable, "")
        if not raw.strip():
            continue
        root = _expand(raw)
        for candidate in (os.path.join(root, "bin"), root):
            if candidate not in directories:
                directories.append(candidate)
    return directories


def _tool_names(name: str) -> List[str]:
    """Return ``name`` plus its prefixed fallbacks, without duplicates."""
    names = [name]
    if name.startswith(TOOL_PREFIX):
        suffix = name[len(TOOL_PREFIX):]
        for prefix in FALLBACK_PREFIXES:
            names.append(prefix + suffix)
    return names


def _local_variants(name: str) -> List[str]:
    """Return the filenames to probe inside an explicit toolchain directory."""
    variants = [name]
    if not name.lower().endswith(".exe"):
        variants.append(name + ".exe")
    return variants


def _find_in_directories(name: str, directories: Sequence[str]) -> Optional[str]:
    """Look for ``name`` inside ``directories``, trying the prefix fallbacks."""
    for directory in directories:
        for candidate in _tool_names(name):
            for variant in _local_variants(candidate):
                path = os.path.join(directory, variant)
                if os.path.isfile(path):
                    return path
    return None


def tool_path(name: str) -> Optional[str]:
    """Locate ``name`` and return an absolute path, or ``None`` when absent.

    An explicit toolchain directory always wins over ``PATH`` so that a user
    who pins ``RISCV_TOOLCHAIN_PATH`` gets exactly that toolchain.
    """
    explicit = _find_in_directories(name, toolchain_search_path())
    if explicit is not None:
        return explicit
    for candidate in _tool_names(name):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def _missing_tool_message(name: str) -> str:
    tried = ", ".join(_tool_names(name))
    directories = toolchain_search_path()
    where = "、".join(directories) if directories else "（未设置）"
    return (
        "找不到 RISC-V 工具链程序 '{name}'。\n"
        "已尝试的程序名：{tried}\n"
        "已尝试的工具链目录：{where}\n"
        "请安装 RISC-V GNU 工具链，并把它的 bin 目录加入 PATH；"
        "或者设置环境变量 {env} 指向工具链根目录"
        "（脚本会自动查找其中的 bin 子目录）。"
    ).format(name=name, tried=tried, where=where, env=TOOLCHAIN_PATH_ENV)


def require_tool(name: str) -> str:
    """Return the path of ``name`` or raise :class:`ToolNotFoundError`."""
    found = tool_path(name)
    if found is None:
        raise ToolNotFoundError(_missing_tool_message(name))
    return found


def emulator_path() -> Optional[str]:
    """Return the emulator executable from ``ZLANG_EMULATOR`` or ``PATH``."""
    configured = os.environ.get(EMULATOR_ENV, "").strip()
    if configured:
        candidate = _expand(configured)
        if os.path.isfile(candidate):
            return candidate
        if os.path.isdir(candidate):
            for name in EMULATOR_NAMES:
                nested = os.path.join(candidate, name)
                if os.path.isfile(nested):
                    return nested
    for name in EMULATOR_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def require_emulator() -> str:
    """Return the emulator executable or raise :class:`ToolNotFoundError`."""
    found = emulator_path()
    if found is not None:
        return found
    configured = os.environ.get(EMULATOR_ENV, "").strip()
    detail = (
        "当前 {env} 的值 '{value}' 不是一个可执行文件。".format(
            env=EMULATOR_ENV, value=configured)
        if configured
        else "当前未设置 {env}。".format(env=EMULATOR_ENV)
    )
    raise ToolNotFoundError(
        "找不到 RISC-V 模拟器 '{names}'。\n"
        "{detail}\n"
        "请把模拟器加入 PATH，或设置环境变量 {env} 指向 rv32emu 可执行文件"
        "（也可以指向仓库自带的 tools/rv32sim.py）。".format(
            names="'、'".join(EMULATOR_NAMES), detail=detail, env=EMULATOR_ENV)
    )


def emulator_command() -> List[str]:
    """Return the argv prefix that starts the emulator.

    ``ZLANG_EMULATOR`` may name either a native executable or a Python script;
    the latter is launched with the interpreter that is already running the
    toolchain, which is what makes ``tools/rv32sim.py`` usable everywhere
    Python is.
    """
    path = require_emulator()
    if path.lower().endswith(".py"):
        return [sys.executable, path]
    return [path]


def read_source(path: PathLike) -> str:
    """Read a Z-Lang source or assembly file as UTF-8 without newline translation."""
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write_text(path: PathLike, text: str) -> None:
    """Write ``text`` as UTF-8 with ``\\n`` line endings, creating parents."""
    directory = os.path.dirname(os.path.abspath(path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def parse_source(source: str, path: str = "") -> ast.Program:
    """Parse and resolve ``source``, returning the resolved program tree.

    The front end is recursive descent, so a pathological input can exhaust the
    interpreter stack before any limit inside the compiler fires.  That is still
    a diagnostic, not a crash: it is reported like every other error.
    """
    try:
        program = parse(source, path)
        return resolve(program, path)
    except RecursionError:
        raise ZLangError("input is nested too deeply", path=path)


def check_overrides(program: ast.Program, overrides: Optional[Mapping[str, int]],
                    path: str = "") -> None:
    """Reject ``--set`` names that cannot possibly change the emitted image."""
    if not overrides:
        return
    for name in sorted(overrides):
        declaration = program.globals_by_name.get(name)
        if declaration is None:
            raise ZLangError("--set names no global variable: " + name, path=path)
        if declaration.element_count > 0:
            raise ZLangError("--set cannot override the array " + name, path=path)


def compile_source(
    source: str,
    path: str = "",
    m_ext: bool = False,
    overrides: Optional[Mapping[str, int]] = None,
) -> str:
    """Compile ``source`` to RISC-V assembly text."""
    program = parse_source(source, path)
    check_overrides(program, overrides, path)
    return generate(program, path, m_ext=m_ext, overrides=overrides)


def compile_file(
    source_path: PathLike,
    assembly_path: Optional[PathLike] = None,
    check: bool = True,
    m_ext: bool = False,
    overrides: Optional[Mapping[str, int]] = None,
) -> str:
    """Compile a source file to assembly and optionally assemble it."""
    source = read_source(source_path)
    assembly = compile_source(source, os.fspath(source_path), m_ext=m_ext,
                               overrides=overrides)
    if assembly_path is None:
        assembly_path = os.path.splitext(os.fspath(source_path))[0] + ASM_SUFFIX
    write_text(assembly_path, assembly)
    if check:
        assemble_source(
            assembly_path,
            os.path.splitext(os.fspath(assembly_path))[0] + OBJ_SUFFIX,
        )
    return os.fspath(assembly_path)


def run_tool(command: Sequence[str]) -> "subprocess.CompletedProcess[bytes]":
    """Run ``command`` and raise :class:`ZLangError` on a non-zero exit."""
    completed = subprocess.run(
        list(command),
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


def assemble_source(
    assembly_path: PathLike,
    object_path: Optional[PathLike] = None,
    march: str = MARCH,
    mabi: str = MABI,
) -> str:
    """Assemble ``assembly_path`` with the RISC-V assembler."""
    assembler = require_tool(TARGET_PREFIX + "as")
    if object_path is None:
        object_path = os.path.splitext(os.fspath(assembly_path))[0] + OBJ_SUFFIX
    command = [
        assembler,
        "-march=" + march,
        "-mabi=" + mabi,
        "-mno-relax",
        "-o",
        os.fspath(object_path),
        os.fspath(assembly_path),
    ]
    run_tool(command)
    return os.fspath(object_path)


def link_object(
    object_path: PathLike,
    executable_path: Optional[PathLike] = None,
    draft: Optional[PathLike] = None,
) -> str:
    """Link an object file into a statically located RISC-V executable."""
    linker = require_tool(TARGET_PREFIX + "ld")
    if executable_path is None:
        executable_path = os.path.splitext(os.fspath(object_path))[0] + ELF_SUFFIX
    if draft is None:
        draft = default_linker_script(os.path.dirname(os.path.abspath(
            os.fspath(executable_path))))
    command = [
        linker,
        "-m",
        "elf32lriscv",
        "--no-relax",
        "-T",
        os.fspath(draft),
        "-o",
        os.fspath(executable_path),
        os.fspath(object_path),
    ]
    run_tool(command)
    return os.fspath(executable_path)


def objcopy_binary(
    executable_path: PathLike,
    binary_path: Optional[PathLike] = None,
) -> str:
    """Copy the loadable sections of ``executable_path`` into a raw binary."""
    objcopy = require_tool(TARGET_PREFIX + "objcopy")
    if binary_path is None:
        binary_path = os.path.splitext(os.fspath(executable_path))[0] + BIN_SUFFIX
    command = [
        objcopy,
        "-O",
        "binary",
        os.fspath(executable_path),
        os.fspath(binary_path),
    ]
    run_tool(command)
    return os.fspath(binary_path)


def default_linker_script(directory: PathLike) -> str:
    """Write the fixed-address linker script into ``directory`` and return it."""
    path = os.path.join(os.fspath(directory), LINKER_SCRIPT_NAME)
    write_text(path, LINKER_SCRIPT)
    return path


def build_program(
    source_path: PathLike,
    output_dir: Optional[PathLike] = None,
    draft: Optional[PathLike] = None,
    link: bool = True,
    m_ext: bool = False,
    overrides: Optional[Mapping[str, int]] = None,
) -> BuildResult:
    """Compile, assemble, link and objcopy ``source_path`` into ``output_dir``."""
    if output_dir is None:
        output_dir = os.path.dirname(os.path.abspath(os.fspath(source_path)))
    stem = os.path.splitext(os.path.basename(os.fspath(source_path)))[0]
    assembly_path = os.path.join(os.fspath(output_dir), stem + ASM_SUFFIX)
    object_path = os.path.join(os.fspath(output_dir), stem + OBJ_SUFFIX)
    elf_path = os.path.join(os.fspath(output_dir), stem + ELF_SUFFIX)
    binary_path = os.path.join(os.fspath(output_dir), stem + BIN_SUFFIX)
    compile_file(source_path, assembly_path, check=False, m_ext=m_ext,
                 overrides=overrides)
    assemble_source(assembly_path, object_path,
                    march=MARCH_M_EXT if m_ext else MARCH)
    result: BuildResult = {
        "source": os.fspath(source_path),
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


def run_binary(
    binary_path: PathLike,
    timeout: float = 60,
    extra: Optional[Sequence[str]] = None,
) -> "subprocess.CompletedProcess[bytes]":
    """Run ``binary_path`` on the RISC-V emulator."""
    command: List[str] = emulator_command()
    if extra:
        command.extend(extra)
    command.append(os.fspath(binary_path))
    return subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def compile_and_run(
    source_path: PathLike,
    build_dir: Optional[PathLike] = None,
    timeout: float = 60,
) -> RunResult:
    """Build ``source_path`` into ``build_dir`` and run it on the emulator."""
    if build_dir is None:
        build_dir = os.path.join(
            os.path.dirname(os.path.abspath(os.fspath(source_path))), "build")
    stem = os.path.splitext(os.path.basename(os.fspath(source_path)))[0]
    target_dir = os.path.join(os.fspath(build_dir), stem)
    if not os.path.isdir(target_dir):
        os.makedirs(target_dir, exist_ok=True)
    result = build_program(source_path, target_dir)
    binary = result["binary"]
    if binary is None:
        raise ToolNotFoundError("程序未能生成可执行文件，无法运行：%s" % result["source"])
    completed = run_binary(binary, timeout=timeout)
    run_result: RunResult = dict(result)  # type: ignore[assignment]
    run_result["stdout"] = completed.stdout
    run_result["stderr"] = completed.stderr
    run_result["returncode"] = completed.returncode
    return run_result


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
