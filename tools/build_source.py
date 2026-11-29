"""Concatenate the stage two compiler fragments into ``src/zcc.z``.

The stage two compiler is developed as ordered fragments under ``src/parts``
because a single file of that size is unwieldy to edit and to diff. This script
joins them in the order listed by :data:`PARTS` and writes the result to
``src/zcc.z``, which is the file the bootstrap loop actually compiles.

Run it from anywhere:

    python tools/build_source.py
"""

from __future__ import annotations

import io
import os
import sys
from typing import List

#: Fragment base names, in the order they must be concatenated.
PARTS: List[str] = [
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

#: Repository root, derived from this file's location.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Directory holding the fragments.
PARTS_DIR = os.path.join(ROOT, "src", "parts")

#: File that receives the concatenation.
TARGET = os.path.join(ROOT, "src", "zcc.z")


def read(path: str) -> str:
    """Read a UTF-8 text file.

    Args:
        path: File to read.

    Returns:
        The file content with newlines left untranslated.
    """
    with io.open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def main() -> int:
    """Join the fragments and rewrite ``src/zcc.z``.

    Each fragment is stripped of its trailing newlines and followed by a single
    blank line, so the seam between two fragments always ends up on a line
    boundary.

    Returns:
        Process exit code, always ``0``.
    """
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
