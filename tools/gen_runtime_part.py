import sys

sys.path.insert(0, ".")

from zlang.runtime import (
    HEADER_LINES,
    RUNTIME_LINES,
    RUNTIME_M_LINES,
    BSS_LINES,
)

LIMIT = 480

SLOTS = 20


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


header_chunks = split_block(list(HEADER_LINES))
body_chunks = split_block(list(RUNTIME_LINES))
m_body_chunks = split_block(list(RUNTIME_M_LINES))
bss_chunks = split_block(list(BSS_LINES))

all_chunks = header_chunks + body_chunks + m_body_chunks + bss_chunks
assert len(all_chunks) <= SLOTS, len(all_chunks)

out = []
out.append("int RTCHUNKS = %d;\n\n" % len(all_chunks))
out.append("int rt_hdr_end = %d;\n\n" % len(header_chunks))
out.append("int rt_body_end = %d;\n\n" % (len(header_chunks) + len(body_chunks)))
out.append("int rt_m_body_start = %d;\n\n" % (len(header_chunks) + len(body_chunks)))
out.append("int rt_m_body_end = %d;\n\n" % (
    len(header_chunks) + len(body_chunks) + len(m_body_chunks)))
out.append("int rtptr[%d];\n\n" % SLOTS)
out.append("int zstrlen(byte s) {\n")
out.append("    int i;\n")
out.append("    i = 0;\n")
out.append("    while (s[i] != 0) {\n")
out.append("        i = i + 1;\n")
out.append("    }\n")
out.append("    return i;\n")
out.append("}\n\n")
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

print("chunks:", len(all_chunks), "header:", len(header_chunks), "body:", len(body_chunks),
      "bss:", len(bss_chunks))
print("max chunk:", max(len("\n".join(chunk)) for chunk in all_chunks))
for index, chunk in enumerate(all_chunks):
    print(index, len("\n".join(chunk)), repr(chunk[0][:40]))
