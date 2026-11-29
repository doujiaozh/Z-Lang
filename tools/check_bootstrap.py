"""Compare stage one and stage two assembly for a single test program.

This is the narrow version of :mod:`tools.bootstrap_loop`: it builds the stage
two compiler, lets it compile one program, and diffs the result against the
assembly produced by the Python stage one compiler. On a mismatch it prints the
first differing line with a small window of context, which is usually enough to
spot the pass that drifted.

Usage:

    python tools/check_bootstrap.py [program-name]

``program-name`` defaults to ``hello`` and names a file under
``tests/programs`` without the ``.z`` suffix.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from zlang.driver import build_program, compile_source, read_source, run_binary, tool_path

#: Scratch directory for the comparison artifacts.
WORK = ROOT / "build" / "stage3"

#: Emulator used to run the stage two compiler.
EMULATOR = os.environ.get("ZLANG_EMULATOR", r"D:\Code\RISC-V-Emu\build\rv32emu.exe")


def ensure(path: Path) -> None:
    """Create a directory, including missing parents.

    Args:
        path: Directory that must exist.
    """
    if not path.is_dir():
        path.mkdir(parents=True)


def run_zcc(zcc_binary: Path, source_path: Path,
            output_path: Path) -> "subprocess.CompletedProcess[bytes]":
    """Run a compiler binary on one source file and save its assembly.

    Args:
        zcc_binary: Compiler image to execute.
        source_path: Z-Lang source file passed as emulated standard input.
        output_path: File receiving the emitted assembly bytes.

    Returns:
        The completed emulator process.
    """
    completed = subprocess.run(
        [EMULATOR, "--max-steps", "80000000", "--input", str(source_path), str(zcc_binary)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=900,
    )
    with open(output_path, "wb") as handle:
        handle.write(completed.stdout)
    return completed


def main() -> int:
    """Compare the two stages for one program.

    Returns:
        ``0`` when the assemblies match, ``1`` when they differ.
    """
    ensure(WORK)
    target = sys.argv[1] if len(sys.argv) > 1 else "hello"
    source = ROOT / "tests" / "programs" / (target + ".z")

    stage1 = build_program(str(source), str(WORK / (target + "_stage1")))
    print("stage1 assembly:", stage1["assembly"])

    zcc_source = ROOT / "src" / "zcc.z"
    zcc_build = build_program(str(zcc_source), str(WORK / "zcc"))
    print("zcc binary:", zcc_build["binary"])

    produced = WORK / (target + "_stage2.s")
    completed = run_zcc(zcc_build["binary"], source, produced)
    print("zcc stderr:", completed.stderr.decode("utf-8", errors="replace").strip())
    print("zcc rc:", completed.returncode)

    stage1_text = read_source(str(stage1["assembly"]))
    stage2_text = read_source(str(produced))
    print("stage1 lines:", stage1_text.count("\n"))
    print("stage2 lines:", stage2_text.count("\n"))
    if stage1_text == stage2_text:
        print("MATCH: stage two output is byte identical to stage one")
        return 0
    print("DIFF: outputs differ")
    a = stage1_text.splitlines()
    b = stage2_text.splitlines()
    limit = min(len(a), len(b))
    for index in range(limit):
        if a[index] != b[index]:
            print("first difference at line", index + 1)
            print("  stage1:", repr(a[index]))
            print("  stage2:", repr(b[index]))
            for offset in range(max(0, index - 3), min(limit, index + 5)):
                print("  %4d| %-46s | %s" % (offset + 1, a[offset][:46], b[offset][:46]))
            break
    else:
        print("common prefix equal; length differs")
    return 1


if __name__ == "__main__":
    sys.exit(main())
