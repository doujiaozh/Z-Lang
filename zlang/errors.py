"""Error type shared by every compiler stage.

Every diagnostic in Z-Lang is a :class:`ZLangError` carrying an optional source
position, so the command line front end can render one uniform message format
no matter which stage rejected the program.
"""

from __future__ import annotations


class ZLangError(Exception):
    """Fatal compilation error with an optional source location.

    The exception keeps the raw message apart from the rendered text so callers
    can decide between the compact form used by ``str(error)`` and the
    file:line:column form produced by :meth:`render`.

    Attributes:
        message: Human readable problem description without a location prefix.
        line: 1-based line number of the offending construct, or ``0`` when the
            position is unknown.
        column: 1-based column number of the offending construct, or ``0`` when
            the position is unknown.
        path: Source file name, or an empty string for anonymous input.
    """

    message: str
    line: int
    column: int
    path: str

    def __init__(self, message: str, line: int = 0, column: int = 0, path: str = "") -> None:
        """Initialize the error and build the ``str()`` representation.

        Args:
            message: Human readable problem description.
            line: 1-based line number of the offending construct.
            column: 1-based column number of the offending construct.
            path: Source file name; an empty string means anonymous input.
        """
        self.message = message
        self.line = line
        self.column = column
        self.path = path
        location = ""
        if line:
            location = " at line %d column %d" % (line, column)
        prefix = ""
        if path:
            prefix = path + ": "
        super().__init__(prefix + message + location)

    def render(self) -> str:
        """Render the diagnostic in compiler style.

        Returns:
            ``path:line:column: message`` when a position is known,
            ``path: message`` when only the file is known, and the bare message
            otherwise.
        """
        text = self.message
        if self.line:
            text = "%s:%d:%d: %s" % (self.path or "<z>", self.line, self.column, self.message)
        elif self.path:
            text = "%s: %s" % (self.path, self.message)
        return text
