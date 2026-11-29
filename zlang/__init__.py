"""Z-Lang stage one compiler package.

The package re-exports the handful of entry points an embedder normally needs:
the shared error type plus the pipeline stages that turn source text into
RV32I assembly.
"""

from __future__ import annotations

from .errors import ZLangError
from .lexer import tokenize, Token
from .parser import parse
from .codegen import generate
from .driver import compile_source

__all__ = [
    "ZLangError",
    "tokenize",
    "Token",
    "parse",
    "generate",
    "compile_source",
]
