import io
import os
import sys

PARTS = [
    "00_data",
    "01_out",
    "02_lexer",
    "03_parser",
    "04_parse_stmt",
    "05_sem",
    "06_gen_expr",
    "06_gen_stmt",
    "07_runtime",
]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARTS_DIR = os.path.join(ROOT, "src", "parts")
TARGET = os.path.join(ROOT, "src", "zcc.z")


def read(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def main():
    blocks = []
    for name in PARTS:
        text = read(os.path.join(PARTS_DIR, name + ".z")).rstrip("\n")
        blocks.append(text)
        blocks.append("")
    text = "\n".join(blocks)
    with io.open(TARGET, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print("wrote %s (%d lines)" % (TARGET, text.count("\n")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
