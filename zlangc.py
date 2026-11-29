"""Stage one compiler entry point.

Running this script puts the repository root on ``sys.path`` and forwards to
:func:`zlang.cli.main`, so ``python zlangc.py program.z`` works straight from a
checkout without installing the package.
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zlang.cli import main


def run(argv: Optional[List[str]] = None) -> int:
    """Forward a command line to the compiler front end.

    Args:
        argv: Argument list without the program name; ``None`` means
            ``sys.argv[1:]``.

    Returns:
        Process exit code: ``0`` on success, ``1`` for a compilation error and
        ``2`` for a usage error.
    """
    return main(argv)


if __name__ == "__main__":
    sys.exit(run())
