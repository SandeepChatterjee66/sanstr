"""Template lexer — the regular (Chomsky type-3) layer of the language.

Token classes are all regular languages:

=========  ================================================================
TEXT       any run not containing ``\\``, ``{{``, ``}}`` or ``$$``
ESCAPE     ``\\`` followed by a reserved token (see :mod:`sanstr.escape`)
VAR        ``$$name(.seg[arg])*( | filter[arg])*([+-]operand)*``  or ``$${…}``
OPEN       ``{{`` not followed by a keyword
CLOSE      ``}}`` with an optional join suffix ``\\n \\t \\f \\s \\0 [[sep]]``
TAG        ``{{ KEYWORD … }}``  (IF ELIF ELSE ENDIF FOR ENDFOR SET INCLUDE)
COMMENT    ``{{# … #}}``
=========  ================================================================

Speed: the scanner never looks at TEXT characters one by one.  A single
compiled search for the four "interesting" prefixes jumps straight to the
next possible token start (the regex engine does this with a fast first-
character scan in C), so plain text costs about as much as ``str.find``.
Only the few characters inside tokens are examined by anchored ``match``
calls, which never backtrack past the token.

Nesting (``{{ … {{ … }} … }}``) is *not* regular — ``{{ⁿ }}ⁿ`` fails the
pumping lemma — which is why the lexer only emits flat tokens and the
balancing is left to the pushdown parser in :mod:`sanstr.template.parser`.

Standalone-line rule: a TAG or COMMENT that is alone on its line (only
spaces/tabs around it) removes that whole line, newline included, so
control structure does not leave blank lines in the output.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from ..errors import TemplateSyntaxError, location_of
from ..escape import escape_at
from .filters import FILTERS, Filter

TEXT, VAR, OPEN, CLOSE, TAG = range(5)
KIND_NAMES = ("TEXT", "VAR", "OPEN", "CLOSE", "TAG")

KEYWORDS = ("IF", "ELIF", "ELSE", "ENDIF", "FOR", "ENDFOR", "SET", "INCLUDE")

_INTEREST = re.compile(r"\\|\{\{|\}\}|\$\$")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DOT = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)")
_PIPE = re.compile(r"[ \t]*\|[ \t]*([A-Za-z_][A-Za-z0-9_]*)")
_ARITH_NUM = re.compile(r"([+-])(\d+(?:\.\d+)?)")
_ARITH_REF = re.compile(r"\+\$\$")
# Fast path: the overwhelmingly common shape `$$name(.ident)*` with nothing complex after
# it, recognised by ONE regex (a single DFA pass) instead of a probe per step.
_FAST = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z_][A-Za-z0-9_]*)*)(?![A-Za-z0-9_\[.+|-]|[ \t]*\|)")
_SPLIT = re.compile(r"\[\[((?:[^\]\\]|\\.|\](?!\]))*)\]\]")
_SEP = re.compile(r"\\([ntfs0])|\[\[((?:[^\]\\]|\\.|\](?!\]))*)\]\]")
_TAG = re.compile(
    r"\{\{[ \t]*(" + "|".join(KEYWORDS) + r")(?=[\s}])"
    r"((?:\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^\"'}]|\}(?!\}))*)\}\}"
)
_TAG_START = re.compile(r"\{\{[ \t]*(" + "|".join(KEYWORDS) + r")(?=[\s}])")
_COMMENT = re.compile(r"\{\{#.*?#\}\}", re.DOTALL)
_SEP_ESC = re.compile(r"\\(.)")
_SEP_MAP = {"n": "\n", "t": "\t", "f": "\f", "s": " ", "0": "", "\\": "\\", "]": "]"}


def decode_sep(raw: str) -> str:
    return _SEP_ESC.sub(lambda m: _SEP_MAP.get(m.group(1), m.group(1)), raw)


class Seg:
    """One ``.name[arg]`` or ``| name[arg]`` step of a reference."""

    __slots__ = ("kind", "ident", "filter", "arg", "src")

    def __init__(self, kind: str, ident: str, filt: Optional[Filter], arg, src: str) -> None:
        self.kind, self.ident, self.filter, self.arg, self.src = kind, ident, filt, arg, src


class VarSpec:
    """A parsed ``$$`` reference."""

    __slots__ = ("name", "split", "segs", "arith", "src", "pos")

    def __init__(self, name: str, pos: int) -> None:
        self.name = name
        self.split: Optional[str] = None
        self.segs: List[Seg] = []
        self.arith: List[Tuple[str, object, str]] = []
        self.src = ""
        self.pos = pos

    def names(self) -> List[str]:
        out = [self.name]
        for _, operand, _ in self.arith:
            if isinstance(operand, VarSpec):
                out += operand.names()
        return out

    def __repr__(self) -> str:
        return f"VarSpec({self.src!r})"


def _syntax(msg: str, src: str, pos: int, name: str, hint: Optional[str] = None) -> TemplateSyntaxError:
    line, col, text = location_of(src, pos)
    return TemplateSyntaxError(msg, source=name, line=line, col=col, snippet=text, hint=hint)


def _bracket(src: str, j: int) -> Optional[Tuple[str, int]]:
    """Balanced ``[...]`` starting at ``src[j] == '['``; returns (inner, end)."""
    depth = 0
    k = j
    n = len(src)
    while k < n:
        c = src[k]
        if c == "\\" and k + 1 < n:
            k += 2
            continue
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return src[j + 1 : k], k + 1
        elif c == "\n":
            return None
        k += 1
    return None


def _filter_arg(f: Filter, raw: Optional[str], src: str, pos: int, name: str):
    try:
        return f.prepare(raw)
    except TemplateSyntaxError as e:
        raise _syntax(e.message, src, pos, name, e.hint)


def scan_ref(src: str, i: int, name: str = "<template>", arith: bool = True) -> Optional[Tuple[VarSpec, int]]:
    """Parse a reference whose ``$$`` ends at ``i``.  None if not a reference."""
    start = i - 2
    if i < len(src) and src[i] == "{":
        close = src.find("}", i + 1)
        if close < 0:
            raise _syntax("unclosed '$${'", src, start, name, hint="write $${name} or $${name.filter}")
        inner = src[i + 1 : close]
        lead = len(inner) - len(inner.lstrip())
        res = scan_ref(inner.strip(), 0, name, arith=False) if inner.strip() else None
        if res is None or res[1] != len(inner.strip()):
            raise _syntax(f"invalid reference '$${{{inner}}}'", src, start, name,
                          hint="inside $${...} use a name followed by .filters or | filters")
        spec = res[0]
        spec.pos = start + lead
        spec.src = src[start : close + 1]
        return spec, close + 1
    f_m = _FAST.match(src, i)
    if f_m is not None:
        spec = VarSpec(f_m.group(1), start)
        if f_m.group(2):
            for ident in f_m.group(2)[1:].split("."):
                f = FILTERS.get(ident)
                arg = _filter_arg(f, None, src, start, name) if f is not None else None
                spec.segs.append(Seg("dot", ident, f, arg, "." + ident))
        spec.src = src[start : f_m.end()]
        return spec, f_m.end()
    m = _IDENT.match(src, i)
    if not m:
        return None
    spec = VarSpec(m.group(0), start)
    j = m.end()
    s = _SPLIT.match(src, j)
    if s:
        spec.split = decode_sep(s.group(1))
        j = s.end()
    while True:
        d = _DOT.match(src, j)
        if d:
            ident = d.group(1)
            f = FILTERS.get(ident)
            k = d.end()
            raw = None
            if f is not None and k < len(src) and src[k] == "[":
                b = _bracket(src, k)
                if b is None:
                    raise _syntax(f"unclosed '[' in argument of filter '{ident}'", src, k, name)
                raw, k = b
            arg = _filter_arg(f, raw, src, d.start(), name) if f is not None else None
            spec.segs.append(Seg("dot", ident, f, arg, src[d.start() : k]))
            j = k
            continue
        p = _PIPE.match(src, j)
        if p and p.group(1) in FILTERS:
            ident = p.group(1)
            f = FILTERS[ident]
            k = p.end()
            raw = None
            if k < len(src) and src[k] == "[":
                b = _bracket(src, k)
                if b is None:
                    raise _syntax(f"unclosed '[' in argument of filter '{ident}'", src, k, name)
                raw, k = b
            spec.segs.append(Seg("pipe", ident, f, _filter_arg(f, raw, src, p.start(), name), src[j:k]))
            j = k
            continue
        break
    while arith:
        a = _ARITH_NUM.match(src, j)
        if a:
            num = a.group(2)
            spec.arith.append((a.group(1), float(num) if "." in num else int(num), a.group(0)))
            j = a.end()
            continue
        r = _ARITH_REF.match(src, j)
        if r:
            sub = scan_ref(src, r.end(), name, arith=False)
            if sub:
                spec.arith.append(("+", sub[0], src[j : sub[1]]))
                j = sub[1]
                continue
        break
    spec.src = src[start:j]
    return spec, j


def tokenize(src: str, name: str = "<template>") -> List[list]:
    """Flat token list: ``[kind, pos, value, bol]`` (bol: TEXT starts a line)."""
    toks: List[list] = []
    buf: List[str] = []
    buf_pos = 0
    i = 0
    n = len(src)
    search = _INTEREST.search

    def flush():
        if buf:
            toks.append([TEXT, buf_pos, "".join(buf), False])
            buf.clear()

    while i < n:
        m = search(src, i)
        if m is None:
            if not buf:
                buf_pos = i
            buf.append(src[i:])
            break
        j = m.start()
        if j > i:
            if not buf:
                buf_pos = i
            buf.append(src[i:j])
        t = m.group(0)
        if t == "\\":
            e = escape_at(src, j)
            if not buf:
                buf_pos = j
            if e:
                buf.append(e[0])
                i = j + e[1]
            else:
                buf.append("\\")
                i = j + 1
        elif t == "$$":
            r = scan_ref(src, j + 2, name)
            if r is None:
                if not buf:
                    buf_pos = j
                buf.append("$$")
                i = j + 2
            else:
                flush()
                toks.append([VAR, j, r[0], False])
                i = r[1]
        elif t == "{{":
            c = _COMMENT.match(src, j) if src.startswith("{{#", j) else None
            if c:
                flush()
                toks.append([TAG, j, ("#", ""), False])
                i = c.end()
                continue
            ts = _TAG_START.match(src, j)  # one cheap probe decides OPEN vs TAG
            if ts:
                tm = _TAG.match(src, j)
                if not tm:
                    kw = ts.group(1)
                    raise _syntax(f"unclosed {kw} tag", src, j, name, hint=f"write {{{{ {kw} … }}}}")
                flush()
                toks.append([TAG, j, (tm.group(1), tm.group(2).strip()), False])
                i = tm.end()
                continue
            if src.startswith("{{#", j):
                raise _syntax("unclosed comment", src, j, name, hint="comments look like {{# … #}}")
            flush()
            toks.append([OPEN, j, None, False])
            i = j + 2
        else:  # '}}'
            flush()
            sm = _SEP.match(src, j + 2)
            if sm:
                sep = _SEP_MAP[sm.group(1)] if sm.group(1) else decode_sep(sm.group(2))
                i = sm.end()
            else:
                sep = None
                i = j + 2
            toks.append([CLOSE, j, sep, False])
    flush()
    _standalone(toks)
    return toks


def _standalone(toks: List[list]) -> None:
    last = len(toks) - 1
    for idx, tok in enumerate(toks):
        if tok[0] != TAG:
            continue
        prev = toks[idx - 1] if idx > 0 else None
        nxt = toks[idx + 1] if idx < last else None
        if prev is None:
            left = True
            lcut = -1
        elif prev[0] == TEXT:
            k = prev[2].rfind("\n")
            left = prev[2][k + 1 :].strip(" \t") == "" and (k >= 0 or idx - 1 == 0 or prev[3])
            lcut = k
        else:
            left = False
        if not left:
            continue
        if nxt is None:
            right = True
            rcut = None
        elif nxt[0] == TEXT:
            k = nxt[2].find("\n")
            head = nxt[2] if k < 0 else nxt[2][:k]
            right = head.strip(" \t") == "" and (k >= 0 or idx + 1 == last)
            rcut = k
        else:
            right = False
        if not right:
            continue
        if prev is not None:
            prev[2] = prev[2][: lcut + 1]
        if nxt is not None:
            nxt[2] = "" if rcut is None or rcut < 0 else nxt[2][rcut + 1 :]
            nxt[3] = True
