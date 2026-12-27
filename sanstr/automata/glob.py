"""Glob patterns with capturing wildcards.

Syntax (a regular language; every construct maps to a regular operator)::

    *        any run of characters except '/'        Star([^/])
    ?        exactly one character except '/'        [^/]
    **       any run of characters, including '/'    Star(Σ)
    **/      zero or more whole directories          ε | Σ*/
    [a-z]    one character from a class              [a-z] − {/}
    [!a-z]   one character not in a class (also [^…])
    {a,b}    alternation of sub-globs (nestable)     a | b
    \\x       the literal character x

Every wildcard (``*``, ``?``, ``**``, ``[...]``, ``{...}``) is a *capture*.
Captures are numbered left to right by their opening position and can be
reused in rename targets as ``*`` (next capture) or ``{N}``.

A glob is compiled twice: to a Python ``re`` pattern (fast, supports
captures) and to an automaton AST (for analysis — emptiness, overlap,
equivalence, DFA pictures).  The two are checked against each other in tests.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import List, Optional, Sequence, Tuple, Union

from ..errors import PatternError
from . import fa
from .charset import CharSet

SLASH = CharSet.of("/")
NOT_SLASH = ~SLASH
ANY = CharSet.any()

WILDCARD_CHARS = set("*?[{")


class _Parser:
    def __init__(self, pattern: str) -> None:
        self.p = pattern
        self.i = 0

    def parse(self, stop: str = "") -> List[tuple]:
        items: List[tuple] = []
        p = self.p
        while self.i < len(p):
            c = p[self.i]
            if c in stop:
                break
            if c == "\\" and self.i + 1 < len(p):
                items.append(("lit", p[self.i + 1]))
                self.i += 2
            elif c == "*":
                if p.startswith("**", self.i):
                    self.i += 2
                    while p.startswith("*", self.i):  # '***' == '**'
                        self.i += 1
                    if self.i < len(p) and p[self.i] == "/":
                        self.i += 1
                        items.append(("dirs",))
                    else:
                        items.append(("dstar",))
                else:
                    self.i += 1
                    items.append(("star",))
            elif c == "?":
                self.i += 1
                items.append(("any",))
            elif c == "[":
                cls = self._class()
                if cls is None:  # unterminated: a literal '['
                    self.i += 1
                    cls = ("lit", "[")
                items.append(cls)
            elif c == "{":
                alt = self._brace()
                if alt is None:  # not an alternation: a literal '{'
                    self.i += 1
                    alt = ("lit", "{")
                items.append(alt)
            else:
                items.append(("lit", c))
                self.i += 1
        return items

    def _class(self) -> Optional[tuple]:
        p, j = self.p, self.i + 1
        negate = j < len(p) and p[j] in "!^"
        if negate:
            j += 1
        ranges: List[Tuple[int, int]] = []
        first = True
        while j < len(p) and (p[j] != "]" or first):
            first = False
            if p[j] == "\\" and j + 1 < len(p):
                lo = p[j + 1]
                j += 2
            else:
                lo = p[j]
                j += 1
            if j + 1 < len(p) and p[j] == "-" and p[j + 1] != "]":
                hi = p[j + 2] if p[j + 1] == "\\" and j + 2 < len(p) else p[j + 1]
                j += 3 if p[j + 1] == "\\" else 2
                if ord(hi) < ord(lo):
                    raise PatternError(f"bad range {lo}-{hi} in glob class", hint="ranges must go low-high, e.g. [a-z]")
                ranges.append((ord(lo), ord(hi)))
            else:
                ranges.append((ord(lo), ord(lo)))
        if j >= len(p):
            return None  # unterminated: '[' is literal
        self.i = j + 1
        cs = CharSet(ranges)
        cs = (~cs if negate else cs) - SLASH
        return ("class", cs)

    def _brace(self) -> Optional[tuple]:
        save = self.i
        self.i += 1
        options = [self.parse(stop=",}")]
        while self.i < len(self.p) and self.p[self.i] == ",":
            self.i += 1
            options.append(self.parse(stop=",}"))
        if self.i >= len(self.p) or self.p[self.i] != "}" or len(options) < 2:
            self.i = save
            return None
        self.i += 1
        return ("alt", options)


def _cs_regex(cs: CharSet) -> str:
    def esc(cp: int) -> str:
        if 0x30 <= cp <= 0x39 or 0x41 <= cp <= 0x5A or 0x61 <= cp <= 0x7A:
            return chr(cp)
        return f"\\U{cp:08x}"

    return "[" + "".join(esc(lo) if lo == hi else f"{esc(lo)}-{esc(hi)}" for lo, hi in cs.ranges) + "]"


def _to_regex(items: Sequence[tuple]) -> str:
    out = []
    for it in items:
        kind = it[0]
        if kind == "lit":
            out.append(re.escape(it[1]))
        elif kind == "star":
            out.append("([^/]*)")
        elif kind == "any":
            out.append("([^/])")
        elif kind == "dstar":
            out.append("(.*)")
        elif kind == "dirs":
            out.append("((?:.*/)?)")
        elif kind == "class":
            out.append("(" + _cs_regex(it[1]) + ")")
        elif kind == "alt":
            out.append("(" + "|".join(_to_regex(o) for o in it[1]) + ")")
    return "".join(out)


def _to_ast(items: Sequence[tuple], ignore_case: bool = False) -> fa.Node:
    parts: List[fa.Node] = []
    for it in items:
        kind = it[0]
        if kind == "lit":
            c = it[1]
            chars = {c, c.lower(), c.upper()} if ignore_case else {c}
            parts.append(fa.Sym(CharSet.of("".join(ch for ch in chars if len(ch) == 1))))
        elif kind == "star":
            parts.append(fa.Star(fa.Sym(NOT_SLASH)))
        elif kind == "any":
            parts.append(fa.Sym(NOT_SLASH))
        elif kind == "dstar":
            parts.append(fa.Star(fa.Sym(ANY)))
        elif kind == "dirs":
            parts.append(fa.Alt([fa.Eps(), fa.Cat([fa.Star(fa.Sym(ANY)), fa.Sym(SLASH)])]))
        elif kind == "class":
            parts.append(fa.Sym(it[1]))
        elif kind == "alt":
            parts.append(fa.Alt([_to_ast(o, ignore_case) for o in it[1]]))
    return fa.Cat(parts)


def _count_captures(items: Sequence[tuple]) -> int:
    n = 0
    for it in items:
        if it[0] in ("star", "any", "dstar", "dirs", "class"):
            n += 1
        elif it[0] == "alt":
            n += 1 + sum(_count_captures(o) for o in it[1])
    return n


class Glob:
    """A compiled glob pattern."""

    __slots__ = ("pattern", "ignore_case", "items", "regex", "ncaptures", "anchored_path")

    def __init__(self, pattern: str, ignore_case: bool = False) -> None:
        if not pattern:
            raise PatternError("empty glob pattern")
        self.pattern = pattern
        self.ignore_case = ignore_case
        self.items = _Parser(pattern).parse()
        flags = re.DOTALL | (re.IGNORECASE if ignore_case else 0)
        self.regex = re.compile(r"\A" + _to_regex(self.items) + r"\Z", flags)
        self.ncaptures = _count_captures(self.items)
        # Patterns containing '/' match the whole relative path, others the basename.
        self.anchored_path = "/" in pattern

    @property
    def has_wildcards(self) -> bool:
        return any(it[0] != "lit" for it in self.items)

    def match(self, name: str) -> Optional[Tuple[str, ...]]:
        """Captures if ``name`` matches, else None."""
        m = self.regex.match(name)
        return m.groups() if m else None

    def matches_path(self, relpath: str) -> bool:
        target = relpath if self.anchored_path else relpath.rsplit("/", 1)[-1]
        return self.regex.match(target) is not None

    def ast(self) -> fa.Node:
        return _to_ast(self.items, self.ignore_case)

    def dfa(self) -> fa.DFA:
        return fa.DFA.from_ast(self.ast())

    def __repr__(self) -> str:
        return f"Glob({self.pattern!r})"


@lru_cache(maxsize=512)
def compile_glob(pattern: str, ignore_case: bool = False) -> Glob:
    return Glob(pattern, ignore_case)


# ---------------------------------------------------------------------------
# Rename targets: '*' / '?' = next capture, {N} = capture N, {0} = whole match
# ---------------------------------------------------------------------------

Piece = Union[str, int]
_REF = re.compile(r"\{(\d+)\}")


def parse_target(target: str, ncaptures: int) -> List[Piece]:
    pieces: List[Piece] = []
    buf: List[str] = []
    seq = 0
    i = 0
    while i < len(target):
        c = target[i]
        if c == "\\" and i + 1 < len(target):
            buf.append(target[i + 1])
            i += 2
            continue
        m = _REF.match(target, i) if c == "{" else None
        if c in "*?" or m:
            if buf:
                pieces.append("".join(buf))
                buf = []
            if m:
                idx = int(m.group(1))
                i = m.end()
            else:
                seq += 1
                idx = seq
                i += 1
                if c == "*" and target.startswith("*", i):  # '**' in target = one capture
                    i += 1
            if idx > ncaptures:
                raise PatternError(
                    f"target refers to capture {idx} but the pattern has only {ncaptures}",
                    hint="each '*', '?', '**', [...] or {...} in the pattern is one capture",
                )
            pieces.append(idx)
            continue
        buf.append(c)
        i += 1
    if buf:
        pieces.append("".join(buf))
    return pieces


def expand_target(pieces: Sequence[Piece], whole: str, captures: Sequence[str]) -> str:
    return "".join(p if isinstance(p, str) else (whole if p == 0 else (captures[p - 1] or "")) for p in pieces)
