"""Compiled template nodes and the renderer.

The parser performs syntax-directed translation straight into these node
objects, so a compiled template is a tree of small objects with a
``render(ctx, scope, out)`` method; rendering appends string pieces to one
list and joins once at the end (O(output) total, no quadratic concatenation).
Everything that can be decided at compile time — filter lookup, filter
arguments, regexes, loop-variable binding, plural candidates — is.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..errors import RenderError, location_of
from ..strings import did_you_mean
from .expr import Expr, evaluate
from .filters import apply_filter
from .lexer import VarSpec
from .values import MISSING, Undefined, as_items, to_number, to_text, truthy

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?\Z")

IRREGULAR_PLURALS = {
    "person": "people", "child": "children", "man": "men", "woman": "women", "mouse": "mice",
    "datum": "data", "index": "indices", "matrix": "matrices", "vertex": "vertices", "leaf": "leaves",
    "life": "lives", "knife": "knives", "wife": "wives", "half": "halves", "self": "selves",
    "criterion": "criteria", "analysis": "analyses", "axis": "axes", "foot": "feet", "tooth": "teeth",
}


def plural_candidates(name: str) -> Tuple[str, ...]:
    """Names whose value a reference to ``name`` would iterate over."""
    out = [name + "s", name + "es"]
    if name.endswith("y") and len(name) > 1:
        out.append(name[:-1] + "ies")
    if name in IRREGULAR_PLURALS:
        out.append(IRREGULAR_PLURALS[name])
    out.append(name + "_list")
    return tuple(out)


class Source:
    __slots__ = ("name", "text")

    def __init__(self, name: str, text: str) -> None:
        self.name, self.text = name, text

    def error(self, msg: str, pos: int, hint: Optional[str] = None) -> RenderError:
        line, col, snippet = location_of(self.text, pos)
        return RenderError(msg, source=self.name, line=line, col=col, snippet=snippet, hint=hint)


class Scope:
    __slots__ = ("vars", "parent")

    def __init__(self, vars: Mapping, parent: Optional["Scope"] = None) -> None:
        self.vars = vars
        self.parent = parent

    def get(self, name: str) -> Any:
        s: Optional[Scope] = self
        while s is not None:
            v = s.vars.get(name, MISSING)
            if v is not MISSING:
                return v
            s = s.parent
        return MISSING

    def names(self) -> List[str]:
        out: List[str] = []
        s: Optional[Scope] = self
        while s is not None:
            out.extend(k for k in s.vars.keys() if isinstance(k, str))
            s = s.parent
        return out


class Context:
    __slots__ = ("strict", "undefined", "doc_scopes", "depth")

    def __init__(self, strict: bool) -> None:
        self.strict = strict
        self.undefined: Dict[str, int] = {}
        self.doc_scopes: List[Scope] = []
        self.depth = 0


def builtin_scope() -> Scope:
    now = datetime.now()
    return Scope({
        "TODAY": now.date().isoformat(),
        "NOW": now.strftime("%Y-%m-%d %H:%M:%S"),
        "YEAR": now.year,
        "PWD": os.getcwd(),
        "ENV": os.environ,
    })


def loop_info(i: int, n: int) -> Dict[str, Any]:
    return {"index": i + 1, "index0": i, "first": i == 0, "last": i == n - 1, "length": n, "revindex": n - i}


# ---------------------------------------------------------------------------
# Reference evaluation
# ---------------------------------------------------------------------------


def _arith(v: Any, ops, scope: Scope, ctx: Context, source: Source) -> Any:
    for op, operand, _src in ops:
        rhs = value_of(operand, scope, ctx, source) if isinstance(operand, VarSpec) else operand
        nv, nr = to_number(v), to_number(rhs)
        if nv is not None and nr is not None:
            r = nv + nr if op == "+" else nv - nr
            v = int(r) if isinstance(r, float) and r.is_integer() and abs(r) < 2**53 else r
            continue
        if isinstance(nr, int) and not isinstance(v, Undefined):
            d = _as_date(v)
            if d is not None:
                delta = timedelta(days=nr if op == "+" else -nr)
                v = (d + delta).isoformat() if isinstance(d, date) and not isinstance(d, datetime) \
                    else (d + delta).strftime("%Y-%m-%d %H:%M:%S")
                continue
        v = to_text(v) + op + to_text(rhs)
    return v


def _as_date(v: Any):
    if isinstance(v, (date, datetime)):
        return v
    if isinstance(v, str):
        s = v.strip()
        try:
            if _DATE.match(s):
                return date.fromisoformat(s)
            if _DATETIME.match(s):
                return datetime.fromisoformat(s)
        except ValueError:
            return None
    return None


def evaluate_ref(spec: VarSpec, scope: Scope, ctx: Context, source: Source) -> Tuple[Any, Optional[str]]:
    """Value of a reference plus any trailing source text that was not a step."""
    v = scope.get(spec.name)
    if v is MISSING:
        v = Undefined(spec.src)
    elif spec.split is not None:
        v = as_items(v, spec.split)
    for idx, seg in enumerate(spec.segs):
        if isinstance(v, Undefined):
            if seg.filter is None:
                break
        elif seg.kind == "dot" and isinstance(v, Mapping):
            if seg.ident in v:
                v = v[seg.ident]
                continue
            if seg.filter is None:  # missing key: undefined (a later default[] may rescue it)
                v = Undefined(spec.src)
                continue
        if seg.filter is not None:
            try:
                v = apply_filter(seg.filter, v, seg.arg)
            except (ValueError, TypeError, OverflowError) as e:
                raise source.error(f"filter '{seg.ident}' failed: {e}", spec.pos)
        else:
            tail = "".join(s.src for s in spec.segs[idx:]) + "".join(a[2] for a in spec.arith)
            return v, tail
    if isinstance(v, Undefined):
        if ctx.strict:
            hint = did_you_mean(spec.name, scope.names())
            raise source.error(f"undefined variable '{spec.name}'", spec.pos, hint)
        ctx.undefined[spec.name] = ctx.undefined.get(spec.name, 0) + 1
        return v, None
    if spec.arith:
        v = _arith(v, spec.arith, scope, ctx, source)
    return v, None


def value_of(spec: VarSpec, scope: Scope, ctx: Context, source: Source) -> Any:
    v, tail = evaluate_ref(spec, scope, ctx, source)
    return to_text(v) + tail if tail else v


def expr_value(spec: VarSpec, scope: Scope, ctx: Context, source: Source) -> Any:
    """Like value_of, but undefined acts as empty (None) inside expressions."""
    v = value_of(spec, scope, ctx, source)
    return None if isinstance(v, Undefined) else v


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------


class Node:
    __slots__ = ()

    def render(self, ctx: Context, scope: Scope, out: List[str]) -> None:  # pragma: no cover
        raise NotImplementedError


def render_all(nodes: Sequence[Node], ctx: Context, scope: Scope, out: List[str]) -> None:
    for n in nodes:
        n.render(ctx, scope, out)


class Text(Node):
    __slots__ = ("s",)

    def __init__(self, s: str) -> None:
        self.s = s

    def render(self, ctx, scope, out):
        out.append(self.s)


class Var(Node):
    __slots__ = ("spec", "source", "directive")

    def __init__(self, spec: VarSpec, source: Source) -> None:
        self.spec, self.source, self.directive = spec, source, False

    def render(self, ctx, scope, out):
        if self.directive:
            return
        v, tail = evaluate_ref(self.spec, scope, ctx, self.source)
        out.append(v if isinstance(v, str) else to_text(v))
        if tail:
            out.append(tail)


class Block(Node):
    """``{{ body }}`` — renders once, or once per item when the body refers
    to the singular of a list variable (``$$name`` with ``names`` defined)."""

    __slots__ = ("children", "sep", "refs", "splits", "source", "pos")

    def __init__(self, children, sep, refs, splits, source, pos) -> None:
        self.children = children
        self.sep = "\n" if sep is None else sep
        self.refs: List[Tuple[str, Tuple[str, ...]]] = refs
        self.splits: Dict[str, str] = splits
        self.source, self.pos = source, pos

    def iteration(self, scope: Scope) -> List[Tuple[str, str, Any]]:
        pairs = []
        for singular, plurals in self.refs:
            if scope.get(singular) is not MISSING:
                continue
            for p in plurals:
                v = scope.get(p)
                if v is not MISSING:
                    pairs.append((singular, p, v))
                    break
        return pairs

    def render(self, ctx, scope, out):
        pairs = self.iteration(scope)
        if not pairs:
            buf: List[str] = []
            render_all(self.children, ctx, Scope({}, scope), buf)
            out.append("".join(buf))
            return
        lists = [as_items(v, self.splits.get(p)) for _, p, v in pairs]
        n = len(lists[0])
        for (s, p, _), lst in zip(pairs, lists):
            if len(lst) != n:
                detail = ", ".join(f"{pp} has {len(ll)}" for (_, pp, _), ll in zip(pairs, lists))
                raise self.source.error(
                    f"cannot iterate {', '.join(pp for _, pp, _ in pairs)} together: {detail} items",
                    self.pos, hint="lists used in one block are walked in lockstep and must be equally long; "
                                   "nest blocks to combine every pair instead")
        names = [s for s, _, _ in pairs]
        record = self.sep == "\f" and ctx.depth == 0
        parts: List[str] = []
        ctx.depth += 1
        try:
            for i in range(n):
                vars_ = {name: lst[i] for name, lst in zip(names, lists)}
                vars_["loop"] = loop_info(i, n)
                child = Scope(vars_, scope)
                buf = []
                render_all(self.children, ctx, child, buf)
                parts.append("".join(buf))
                if record:
                    ctx.doc_scopes.append(child)
        finally:
            ctx.depth -= 1
        out.append(self.sep.join(parts))


class If(Node):
    __slots__ = ("branches", "orelse", "source", "pos")

    def __init__(self, branches: List[Tuple[Expr, List[Node]]], orelse: Optional[List[Node]], source, pos) -> None:
        self.branches, self.orelse, self.source, self.pos = branches, orelse, source, pos

    def render(self, ctx, scope, out):
        resolve = lambda spec: expr_value(spec, scope, ctx, self.source)  # noqa: E731
        for cond, body in self.branches:
            if truthy(evaluate(cond, resolve)):
                render_all(body, ctx, scope, out)
                return
        if self.orelse:
            render_all(self.orelse, ctx, scope, out)


class For(Node):
    __slots__ = ("var", "expr", "sep", "children", "source", "pos")

    def __init__(self, var: str, expr: Expr, sep: str, children: List[Node], source, pos) -> None:
        self.var, self.expr, self.sep, self.children, self.source, self.pos = var, expr, sep, children, source, pos

    def render(self, ctx, scope, out):
        items = as_items(evaluate(self.expr, lambda spec: expr_value(spec, scope, ctx, self.source)))
        n = len(items)
        record = self.sep == "\f" and ctx.depth == 0
        parts: List[str] = []
        ctx.depth += 1
        try:
            for i, item in enumerate(items):
                child = Scope({self.var: item, "loop": loop_info(i, n)}, scope)
                buf: List[str] = []
                render_all(self.children, ctx, child, buf)
                parts.append("".join(buf))
                if record:
                    ctx.doc_scopes.append(child)
        finally:
            ctx.depth -= 1
        out.append(self.sep.join(parts))


class Set(Node):
    __slots__ = ("name", "expr", "source")

    def __init__(self, name: str, expr: Expr, source) -> None:
        self.name, self.expr, self.source = name, expr, source

    def render(self, ctx, scope, out):
        value = evaluate(self.expr, lambda spec: expr_value(spec, scope, ctx, self.source))
        if isinstance(scope.vars, dict):
            scope.vars[self.name] = value
        else:  # pragma: no cover - root scopes are always dicts
            raise self.source.error("cannot SET here", 0)
