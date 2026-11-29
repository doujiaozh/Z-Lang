import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from zlang.driver import assemble_source, build_program, default_linker_script
from zlang.driver import link_object, objcopy_binary
from zlang.driver import read_source, write_text

WORK = ROOT / "build" / "bootstrap"
EMULATOR = os.environ.get("ZLANG_EMULATOR", r"D:\Code\RISC-V-Emu\build\rv32emu.exe")

MAX_STEPS = "900000000"


def ensure(path):
    if not path.is_dir():
        path.mkdir(parents=True)


def run_zcc(binary, source, output):
    completed = subprocess.run(
        [EMULATOR, "--max-steps", MAX_STEPS, "--input", str(source), str(binary)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=3600,
    )
    write_text(str(output), completed.stdout.decode("utf-8", errors="replace"))
    return completed


def build_from_assembly(assembly, directory, stem):
    ensure(directory)
    asm_path = directory / (stem + ".s")
    obj_path = directory / (stem + ".o")
    elf_path = directory / (stem + ".elf")
    bin_path = directory / (stem + ".bin")
    write_text(str(asm_path), read_source(str(assembly)))
    assemble_source(str(asm_path), str(obj_path))
    script = default_linker_script(str(directory))
    link_object(str(obj_path), str(elf_path), script)
    objcopy_binary(str(elf_path), str(bin_path))
    return bin_path


def main():
    ensure(WORK)
    compiler_source = ROOT / "src" / "zcc.z"
    test_source = ROOT / "tests" / "programs" / "fib.z"

    stage1 = build_program(str(compiler_source), str(WORK / "stage1"))
    print("[1] stage one built the bootstrap compiler:", stage1["binary"])

    self_out = WORK / "zcc_by_zcc.s"
    completed = run_zcc(stage1["binary"], compiler_source, self_out)
    print("[2] self compilation rc:", completed.returncode)

    reference = read_source(str(stage1["assembly"]))
    produced = read_source(str(self_out))
    print("[3] stage one assembly chars:", len(reference))
    print("[3] self compiled chars:  ", len(produced))
    if reference != produced:
        print("[3] FAIL: self compilation output differs")
        return 1
    print("[3] PASS: self compilation is character identical")

    stage2 = build_from_assembly(self_out, WORK / "stage2", "zcc2")
    print("[4] stage two compiler binary:", stage2)

    fib_stage1 = build_program(str(test_source), str(WORK / "fib1"))
    fib_stage2_asm = WORK / "fib_by_stage2.s"
    completed = run_zcc(stage2, test_source, fib_stage2_asm)
    print("[5] stage two compiled fib, rc:", completed.returncode)

    fib_reference = read_source(str(fib_stage1["assembly"]))
    fib_produced = read_source(str(fib_stage2_asm))
    if fib_reference != fib_produced:
        print("[5] FAIL: fib assembly differs between stages")
        return 1
    print("[5] PASS: stage two emitted byte identical fib assembly")

    fib_binary = build_from_assembly(fib_stage2_asm, WORK / "fib2", "fib2")
    completed = subprocess.run(
        [EMULATOR, str(fib_binary)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    output = completed.stdout.decode("utf-8", errors="replace")
    print("[6] fib output from stage two build:", repr(output))
    if completed.returncode != 0 or output != "fib(10)=55\n":
        print("[6] FAIL: unexpected fib result")
        return 1
    print("[6] PASS: bootstrap closed loop verified")
    return 0


if __name__ == "__main__":
    sys.exit(main())
