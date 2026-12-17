#!/usr/bin/env python3
"""Generate SHA-256 fixed-point report for the Z-Lang self-hosting bootstrap."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import bootstrap_loop as bl
from zlang.driver import build_program, emulator_command, read_source

WORK = ROOT / "build" / "bootstrap_report"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def rel(path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except Exception:
        return str(path)


def main() -> int:
    bl.ensure(WORK)
    compiler_source = ROOT / "src" / "zcc.z"
    test_source = ROOT / "tests" / "programs" / "fib.z"

    stage1 = build_program(str(compiler_source), str(WORK / "stage1"))
    stage1_asm = stage1["assembly"]
    stage1_bin = stage1["binary"]

    self_out = WORK / "zcc_by_zcc.s"
    completed = bl.run_zcc(stage1_bin, compiler_source, self_out)
    if completed.returncode != 0:
        print("stage1 self-compile failed", file=sys.stderr)
        return 1

    ref_text = read_source(str(stage1_asm))
    prod_text = read_source(str(self_out))
    if ref_text != prod_text:
        print("FAIL: self-compile assembly differs", file=sys.stderr)
        return 1

    stage2_bin = bl.build_from_assembly(self_out, WORK / "stage2", "zcc2")

    fib1 = build_program(str(test_source), str(WORK / "fib1"))
    fib_stage2_asm = WORK / "fib_by_stage2.s"
    completed = bl.run_zcc(stage2_bin, test_source, fib_stage2_asm)
    if completed.returncode != 0:
        print("stage2 compile fib failed", file=sys.stderr)
        return 1

    fib_ref = read_source(str(fib1["assembly"]))
    fib_prod = read_source(str(fib_stage2_asm))
    if fib_ref != fib_prod:
        print("FAIL: fib assembly differs between stages", file=sys.stderr)
        return 1

    fib_bin = bl.build_from_assembly(fib_stage2_asm, WORK / "fib2", "fib2")

    completed = subprocess.run(
        emulator_command() + [str(fib_bin)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    fib_output = completed.stdout.decode("utf-8", errors="replace")
    if completed.returncode != 0 or fib_output != "fib(10)=55\n":
        print("FAIL: unexpected fib output: {!r}".format(fib_output), file=sys.stderr)
        return 1

    report = {
        "compiler_source": rel(compiler_source),
        "stage1_assembly": {
            "path": rel(stage1_asm),
            "sha256": sha256_file(stage1_asm),
            "bytes": Path(stage1_asm).stat().st_size,
        },
        "stage2_assembly": {
            "path": rel(self_out),
            "sha256": sha256_file(self_out),
            "bytes": self_out.stat().st_size,
        },
        "stage1_binary": {
            "path": rel(stage1_bin),
            "sha256": sha256_file(stage1_bin),
            "bytes": Path(stage1_bin).stat().st_size,
        },
        "stage2_binary": {
            "path": rel(stage2_bin),
            "sha256": sha256_file(stage2_bin),
            "bytes": stage2_bin.stat().st_size,
        },
        "fib_stage1_assembly": {
            "path": rel(fib1["assembly"]),
            "sha256": sha256_file(fib1["assembly"]),
            "bytes": Path(fib1["assembly"]).stat().st_size,
        },
        "fib_stage2_assembly": {
            "path": rel(fib_stage2_asm),
            "sha256": sha256_file(fib_stage2_asm),
            "bytes": fib_stage2_asm.stat().st_size,
        },
        "fib_stage2_binary": {
            "path": rel(fib_bin),
            "sha256": sha256_file(fib_bin),
            "bytes": fib_bin.stat().st_size,
        },
        "self_compile_identical": True,
        "fib_compile_identical": True,
        "fib_output": fib_output,
    }

    out_path = WORK / "report.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print("report saved to", out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
