"""Regenerate src/parts/07_runtime.z from zlang/runtime.py.

The runtime that ships with every Z-Lang image exists twice: once as the Python
string constants the stage one compiler concatenates into its output, and once
as ``int`` array initialisers in the bootstrap compiler, which has to emit the
exact same text from its own source.  Two copies of 8 KB of assembly drift apart
in minutes, so this script derives the second copy from the first and then
splits it into chunks small enough to be ordinary string literals.

    python tools/gen_runtime_part.py

Run it after touching zlang/runtime.py, then tools/build_source.py.
"""

import sys

sys.path.insert(0, ".")

from zlang.runtime import (
    HEADER_LINES,
    RUNTIME_LINES,
    RUNTIME_M_LINES,
    BSS_LINES,
)

LIMIT = 480

SLOTS = 24

PROLOGUE = """\
/* 生成物，勿手改：由 tools/gen_runtime_part.py 从 zlang/runtime.py 抽出。
 *
 * 这些字节串就是随每个 Z-Lang 程序一起发射的运行时（_start 与 __z_*）。
 * 为什么切块：一个 8 KB 的字面量会在 .rodata 里躺一整块，而阶段二编译器
 * 每次只按需 putzs 一块；切块还顺带绕开了单条字符串字面量的长度上限。
 * rt_hdr_end / rt_body_end / rt_m_body_start / rt_m_body_end 就是四段的分界，
 * 代码生成按 zcc_m_ext 选用 RV32I 段还是 M 扩展段。
 */

"""


def split_block(lines, limit=LIMIT):
    chunks = []
    current = []
    size = 0
    for line in lines:
        addition = len(line) + 1
        if current and size + addition > limit:
            chunks.append(current)
            current = []
            size = 0
        current.append(line)
        size += addition
    if current:
        chunks.append(current)
    return chunks


def main():
    header_chunks = split_block(list(HEADER_LINES))
    body_chunks = split_block(list(RUNTIME_LINES))
    m_body_chunks = split_block(list(RUNTIME_M_LINES))
    bss_chunks = split_block(list(BSS_LINES))

    all_chunks = header_chunks + body_chunks + m_body_chunks + bss_chunks
    assert len(all_chunks) <= SLOTS, len(all_chunks)

    out = [PROLOGUE]
    out.append("int RTCHUNKS = %d;\n\n" % len(all_chunks))
    out.append("int rt_hdr_end = %d;\n\n" % len(header_chunks))
    out.append("int rt_body_end = %d;\n\n" % (len(header_chunks) + len(body_chunks)))
    out.append("int rt_m_body_start = %d;\n\n" % (len(header_chunks) + len(body_chunks)))
    out.append("int rt_m_body_end = %d;\n\n" % (
        len(header_chunks) + len(body_chunks) + len(m_body_chunks)))
    out.append("int rtptr[%d];\n\n" % SLOTS)
    out.append("int rt_load() {\n")
    for index, chunk in enumerate(all_chunks):
        text = ("\\n".join(chunk)) + "\\n"
        out.append('    rtptr[%d] = "%s";\n' % (index, text))
    out.append("    return 0;\n")
    out.append("}\n\n")
    out.append("int emit_rt(int from, int to) {\n")
    out.append("    int i;\n")
    out.append("    i = from;\n")
    out.append("    while (i < to) {\n")
    out.append("        putzs(rtptr[i]);\n")
    out.append("        i = i + 1;\n")
    out.append("    }\n")
    out.append("    return 0;\n")
    out.append("}\n")

    with open("src/parts/07_runtime.z", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("".join(out))

    print("chunks:", len(all_chunks), "header:", len(header_chunks),
          "body:", len(body_chunks), "m_body:", len(m_body_chunks),
          "bss:", len(bss_chunks))
    print("max chunk:", max(len("\n".join(chunk)) for chunk in all_chunks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
