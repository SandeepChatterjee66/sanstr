"""Escaping as a pair of finite-state transducers.

The template language reserves a small set of *tokens*::

    \\   {{   }}   $$   [[   ]]   ->   |

``escape`` is a deterministic transducer that prefixes each reserved token
with a backslash; a backslash itself is escaped only when it would otherwise
form an escape sequence (i.e. it is followed by a reserved token), so
Windows paths like ``C:\\Users`` pass through unchanged.

``unescape`` is the inverse transducer — the exact escape rule the template
lexer applies.  Both read at most two characters of lookahead, which makes
them *subsequential* (deterministic, bounded-delay) transducers; their
composition is the identity::

    unescape(escape(s)) == s            for every string s
    render(escape(s), {}) == s          for every string s

Both properties are tested on random strings over the reserved alphabet.
"""

from __future__ import annotations

import re

RESERVED = ("\\", "{{", "}}", "$$", "[[", "]]", "->", "|")

_tokens = "|".join(re.escape(t) for t in RESERVED if t != "\\")
# A reserved token, or a backslash that is followed by a backslash or a token.
_ESCAPE = re.compile(r"\\(?=\\|" + _tokens + r")|" + _tokens)
_UNESCAPE = re.compile(r"\\(\\|" + _tokens + r")")


def escape(text: str) -> str:
    return _ESCAPE.sub(lambda m: "\\" + m.group(0), text)


def unescape(text: str) -> str:
    return _UNESCAPE.sub(lambda m: m.group(1), text)


def escape_at(text: str, pos: int):
    """If an escape sequence starts at ``pos``, return (literal, length)."""
    m = _UNESCAPE.match(text, pos)
    return (m.group(1), m.end() - pos) if m else None
