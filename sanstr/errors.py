"""Error types.

Every error sanstr raises derives from :class:`SanstrError`.  Errors that come
from parsing user input carry a *location* (source name, line, column) and an
optional *hint*, and render as compiler-style diagnostics::

    people.txt:3:9: error: unterminated multi-line string
        names = ''''
                ^
      hint: close the block with a line containing only '''
"""

from __future__ import annotations

from typing import Optional

__all__ = [
    "SanstrError",
    "DeclarationError",
    "TemplateSyntaxError",
    "RenderError",
    "PatternError",
    "PlanError",
    "location_of",
]


class SanstrError(Exception):
    """Base class for all sanstr errors."""

    def __init__(
        self,
        message: str,
        *,
        source: Optional[str] = None,
        line: Optional[int] = None,
        col: Optional[int] = None,
        snippet: Optional[str] = None,
        hint: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.source = source
        self.line = line
        self.col = col
        self.snippet = snippet
        self.hint = hint

    def __str__(self) -> str:
        where = ""
        if self.source or self.line:
            parts = [self.source or "<input>"]
            if self.line:
                parts.append(str(self.line))
                if self.col:
                    parts.append(str(self.col))
            where = ":".join(parts) + ": "
        out = [f"{where}{self.message}"]
        if self.snippet is not None:
            out.append("    " + self.snippet.rstrip("\n"))
            if self.col:
                # Re-create the line's leading whitespace so tabs line up.
                lead = "".join(c if c == "\t" else " " for c in self.snippet[: self.col - 1])
                out.append("    " + lead + "^")
        if self.hint:
            out.append(f"  hint: {self.hint}")
        return "\n".join(out)


class DeclarationError(SanstrError):
    """A declaration (variables) file could not be parsed."""


class TemplateSyntaxError(SanstrError):
    """A template could not be parsed."""


class RenderError(SanstrError):
    """A template parsed but could not be rendered (strict mode, bad data)."""


class PatternError(SanstrError):
    """A replacement, glob or regex pattern is invalid."""


class PlanError(SanstrError):
    """A file operation plan is unsafe (collisions, overwrites, escapes)."""


def location_of(text: str, pos: int):
    """Return ``(line, col, line_text)`` (1-based) for offset ``pos`` in ``text``."""
    line = text.count("\n", 0, pos) + 1
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    if end < 0:
        end = len(text)
    return line, pos - start + 1, text[start:end]
