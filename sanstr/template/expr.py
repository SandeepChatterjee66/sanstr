"""Condition expressions — a context-free (type-2) sub-language.

Grammar (precedence climbing / Pratt parsing, LL(1), linear time)::

    expr    := or
    or      := and   ( ("or" | "||") and )*
    and     := not   ( ("and" | "&&") not )*
    not     := ("not" | "!") not | cmp
    cmp     := operand ( OP operand )?          OP ∈ == != < <= > >= in "not in"
                                                     contains startswith endswith matches
    operand := $$ref | "string" | 'string' | number | true | false
             | range (1...5, a...z, 2024-01-01...2024-01-07) | "(" expr ")"

``$$ref`` operands are scanned by the *same* reference scanner as the
template body, so filters and arithmetic behave identically everywhere.
Keywords are case-insensitive.  Evaluation is a tree walk over a closed set
of node types; nothing is ever passed to ``eval``.
"""

from __future__ import annotations

import re
from typing import Any, List, Optional, Tuple

from ..declarations import parse_range
from ..errors import DeclarationError, TemplateSyntaxError, location_of
from .lexer import VarSpec, scan_ref
from .values import Undefined, as_items, to_number, to_text, truthy

_TOKEN = re.compile(
    r"""\s*(?:
      (?P<range>(?:[+-]?\d[\w-]*|'[^']'|"[^"]")\s*\.\.\.\s*(?:[+-]?\d[\w-]*|'[^']'|"[^"]"))
    | (?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
    | (?P<num>[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)
    | (?P<op>==|!=|<=|>=|&&|\|\||[<>()!=])
    | (?P<ref>\$\$)
    | (?P<word>[A-Za-z_][A-Za-z0-9_]*)
    )""",
    re.VERBOSE,
)
_STR_ESC = re.compile(r"\\(.)")
_ESC_MAP = {"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}  # others stay as typed (regexes!)

WORD_OPS = {"in", "contains", "startswith", "endswith", "matches"}
CMP_OPS = {"==", "!=", "<", "<=", ">", ">=", "=", "in", "not in", "contains", "startswith", "endswith", "matches"}

# AST: ("lit", v) | ("var", VarSpec) | ("not", e) | ("and", a, b) | ("or", a, b) | ("cmp", op, a, b)
Expr = tuple


class _Parser:
    def __init__(self, src: str, offset: int, full: str, name: str) -> None:
        self.src, self.offset, self.full, self.name = src, offset, full, name
        self.toks: List[Tuple[str, Any, int]] = []
        self._lex()
        self.i = 0

    def error(self, msg: str, pos: Optional[int] = None, hint: Optional[str] = None) -> TemplateSyntaxError:
        at = self.offset + (pos if pos is not None else len(self.src))
        line, col, text = location_of(self.full, min(at, len(self.full)))
        return TemplateSyntaxError(msg, source=self.name, line=line, col=col, snippet=text, hint=hint)

    def _lex(self) -> None:
        s, i = self.src, 0
        while True:
            while i < len(s) and s[i].isspace():
                i += 1
            if i >= len(s):
                break
            m = _TOKEN.match(s, i)
            if not m:
                raise self.error(f"unexpected character {s[i]!r} in expression", i)
            pos = m.start(m.lastgroup)
            kind = m.lastgroup
            if kind == "ref":
                r = scan_ref(s, m.end(), self.name)
                if r is None:
                    raise self.error("expected a variable name after $$", pos)
                spec, end = r
                spec.pos += self.offset
                self.toks.append(("var", spec, pos))
                i = end
                continue
            text = m.group(kind)
            if kind == "str":
                self.toks.append(("lit", _STR_ESC.sub(lambda e: _ESC_MAP.get(e.group(1), "\\" + e.group(1)), text[1:-1]), pos))
            elif kind == "num":
                self.toks.append(("lit", to_number(text), pos))
            elif kind == "range":
                a, b = [x.strip().strip("'\"") for x in text.split("...", 1)]
                try:
                    self.toks.append(("lit", parse_range(a, b), pos))
                except DeclarationError as e:
                    raise self.error(e.message, pos, e.hint)
            elif kind == "op":
                self.toks.append(("op", {"&&": "and", "||": "or", "!": "not", "=": "=="}.get(text, text), pos))
            else:
                w = text.lower()
                if w in ("and", "or", "not") or w in WORD_OPS:
                    self.toks.append(("op", w, pos))
                elif w in ("true", "false"):
                    self.toks.append(("lit", w == "true", pos))
                else:
                    self.toks.append(("word", text, pos))
            i = m.end()

    def peek(self) -> Optional[Tuple[str, Any, int]]:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self) -> Tuple[str, Any, int]:
        t = self.toks[self.i]
        self.i += 1
        return t

    def parse(self) -> Expr:
        if not self.toks:
            raise self.error("empty expression", 0, hint="e.g. {{ IF $$age >= 18 }}")
        e = self.or_()
        if self.peek() is not None:
            t = self.peek()
            raise self.error(f"unexpected {t[1]!r} in expression", t[2],
                             hint="combine conditions with 'and' / 'or'")
        return e

    def or_(self) -> Expr:
        e = self.and_()
        while self.peek() and self.peek()[:2] == ("op", "or"):
            self.take()
            e = ("or", e, self.and_())
        return e

    def and_(self) -> Expr:
        e = self.not_()
        while self.peek() and self.peek()[:2] == ("op", "and"):
            self.take()
            e = ("and", e, self.not_())
        return e

    def not_(self) -> Expr:
        t = self.peek()
        if t and t[:2] == ("op", "not"):
            nxt = self.toks[self.i + 1] if self.i + 1 < len(self.toks) else None
            if not (nxt and nxt[:2] == ("op", "in")):
                self.take()
                return ("not", self.not_())
        return self.cmp()

    def cmp(self) -> Expr:
        left = self.operand()
        t = self.peek()
        if t and t[0] == "op":
            op = t[1]
            if op == "not" and self.i + 1 < len(self.toks) and self.toks[self.i + 1][:2] == ("op", "in"):
                self.take()
                op = "not in"
            if op in CMP_OPS:
                self.take()
                right = self.operand()
                if op == "matches" and right[0] == "lit":
                    try:
                        right = ("re", re.compile(to_text(right[1])))
                    except re.error as e:
                        raise self.error(f"invalid regular expression: {e}", t[2])
                return ("cmp", "==" if op == "=" else op, left, right)
        return left

    def operand(self) -> Expr:
        t = self.peek()
        if t is None:
            raise self.error("expression ended early", None, hint="a value is missing after an operator")
        self.take()
        kind, val, pos = t
        if kind == "lit":
            return ("lit", val)
        if kind == "var":
            return ("var", val)
        if kind == "op" and val == "(":
            e = self.or_()
            c = self.peek()
            if not c or c[:2] != ("op", ")"):
                raise self.error("missing ')'", pos)
            self.take()
            return e
        if kind == "word":
            raise self.error(f"unknown name {val!r}", pos,
                             hint=f'use $${val} for a variable or "{val}" for text')
        raise self.error(f"unexpected {val!r}", pos)


def parse_expr(src: str, offset: int = 0, full: Optional[str] = None, name: str = "<template>") -> Expr:
    return _Parser(src, offset, full if full is not None else src, name).parse()


def expr_refs(e: Expr) -> List[VarSpec]:
    if e[0] == "var":
        return [e[1]]
    if e[0] in ("lit", "re"):
        return []
    return [r for sub in e[1:] if isinstance(sub, tuple) for r in expr_refs(sub)]


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


_TRUE_WORDS = frozenset(("true", "yes", "on", "1"))
_FALSE_WORDS = frozenset(("false", "no", "off", "0", ""))


def as_bool(v: Any) -> Optional[bool]:
    """A boolean reading of v, or None when v is not boolean-like."""
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    t = to_text(v).strip().lower()
    return True if t in _TRUE_WORDS else False if t in _FALSE_WORDS else None


def _eq(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        ba, bb = as_bool(a), as_bool(b)
        return ba is not None and ba == bb
    na, nb = to_number(a), to_number(b)
    if na is not None and nb is not None:
        return na == nb
    return to_text(a) == to_text(b)


def _order(a: Any, b: Any) -> Tuple[Any, Any]:
    na, nb = to_number(a), to_number(b)
    if na is not None and nb is not None:
        return na, nb
    return to_text(a), to_text(b)


def _contains(container: Any, item: Any) -> bool:
    if isinstance(container, (list, tuple, range)):
        return any(_eq(x, item) for x in container)
    if isinstance(container, Undefined):
        return False
    return to_text(item) in to_text(container)


def compare(op: str, a: Any, b: Any) -> bool:
    if op == "==":
        return _eq(a, b)
    if op == "!=":
        return not _eq(a, b)
    if op in ("<", "<=", ">", ">="):
        x, y = _order(a, b)
        return {"<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y}[op]
    if op == "in":
        return _contains(b, a)
    if op == "not in":
        return not _contains(b, a)
    if op == "contains":
        return _contains(a, b)
    if op == "startswith":
        return to_text(a).startswith(to_text(b))
    if op == "endswith":
        return to_text(a).endswith(to_text(b))
    if op == "matches":
        rx = b if isinstance(b, re.Pattern) else re.compile(to_text(b))
        return rx.search(to_text(a)) is not None
    raise ValueError(op)


def evaluate(e: Expr, resolve) -> Any:
    """Evaluate with ``resolve(VarSpec) -> value``."""
    k = e[0]
    if k == "lit":
        return e[1]
    if k == "var":
        return resolve(e[1])
    if k == "re":
        return e[1]
    if k == "not":
        return not truthy(evaluate(e[1], resolve))
    if k == "and":
        return truthy(evaluate(e[1], resolve)) and truthy(evaluate(e[2], resolve))
    if k == "or":
        return truthy(evaluate(e[1], resolve)) or truthy(evaluate(e[2], resolve))
    if k == "cmp":
        return compare(e[1], evaluate(e[2], resolve), evaluate(e[3], resolve))
    raise ValueError(k)


def to_source(e: Expr) -> str:
    k = e[0]
    if k == "lit":
        v = e[1]
        return repr(v) if isinstance(v, str) else to_text(v)
    if k == "var":
        return e[1].src
    if k == "re":
        return repr(e[1].pattern)
    if k == "not":
        return f"not {to_source(e[1])}"
    if k in ("and", "or"):
        return f"({to_source(e[1])} {k} {to_source(e[2])})"
    return f"{to_source(e[2])} {e[1]} {to_source(e[3])}"


__all__ = ["parse_expr", "evaluate", "compare", "expr_refs", "to_source", "as_items"]
