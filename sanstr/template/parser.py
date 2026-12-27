"""Template parser — the context-free (Chomsky type-2) layer.

Grammar (LL(1) over the lexer's tokens)::

    template := item*
    item     := TEXT | VAR
              | OPEN item* CLOSE                                   (block)
              | TAG(IF e) item* (TAG(ELIF e) item*)* (TAG(ELSE) item*)? TAG(ENDIF)
              | TAG(FOR x IN e [SEP s]) item* TAG(ENDFOR)
              | TAG(SET x = e) | TAG(INCLUDE name) | TAG(#)

Every production is chosen by the *current* token alone, so the parser is a
deterministic pushdown automaton: one explicit stack of open frames, one
pass, O(tokens) time and no recursion — deeply nested templates cannot hit
Python's recursion limit.  The stack also gives precise diagnostics: an
unclosed construct is reported at the position where it was opened.
"""

from __future__ import annotations

import re
from typing import Callable, List, Optional, Sequence, Set as SetT, Tuple

from ..errors import SanstrError, TemplateSyntaxError, location_of
from .expr import Expr, expr_refs, parse_expr
from .lexer import CLOSE, OPEN, TAG, TEXT, VAR, VarSpec, tokenize
from .nodes import Block, For, If, Node, Set, Source, Text, Var, plural_candidates

Loader = Callable[[str, str], Tuple[str, str]]  # (name, from_name) -> (source text, resolved name)

_FOR = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*)\s+(?i:IN)\s+(.+?)(?:\s+(?i:SEP)\s+(\"(?:[^\"\\]|\\.)*\"|'[^']*'))?\Z", re.DOTALL)
_SET = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)\Z", re.DOTALL)
_BARE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_INCLUDE = re.compile(r"\"((?:[^\"\\]|\\.)*)\"|'([^']*)'|(\S+)\Z")
_STR_ESC = re.compile(r"\\(.)")


class _Frame:
    __slots__ = ("kind", "pos", "children", "branches", "orelse", "data")

    def __init__(self, kind: str, pos: int, data=None) -> None:
        self.kind = kind
        self.pos = pos
        self.children: List[Node] = []
        self.branches: List[Tuple[Expr, List[Node]]] = []
        self.orelse: Optional[List[Node]] = None
        self.data = data


def _err(src: Source, msg: str, pos: int, hint: Optional[str] = None) -> TemplateSyntaxError:
    line, col, text = location_of(src.text, pos)
    return TemplateSyntaxError(msg, source=src.name, line=line, col=col, snippet=text, hint=hint)


def _line(src: Source, pos: int) -> int:
    return src.text.count("\n", 0, pos) + 1


_OPENER = {"block": "{{", "if": "IF", "for": "FOR"}
_CLOSER = {"block": "}}", "if": "{{ ENDIF }}", "for": "{{ ENDFOR }}"}


def parse(text: str, name: str = "<template>", loader: Optional[Loader] = None,
          _stack: Tuple[str, ...] = (), warnings: Optional[List[str]] = None) -> List[Node]:
    source = Source(name, text)
    warnings = warnings if warnings is not None else []
    root = _Frame("root", 0)
    stack: List[_Frame] = [root]

    def arg_offset(pos: int, arg: str) -> int:
        k = text.find(arg, pos) if arg else -1
        return k if k >= 0 else pos

    for kind, pos, val, _bol in tokenize(text, name):
        top = stack[-1]
        if kind == TEXT:
            if val:
                top.children.append(Text(val))
        elif kind == VAR:
            top.children.append(Var(val, source))
        elif kind == OPEN:
            stack.append(_Frame("block", pos))
        elif kind == CLOSE:
            if top.kind == "block":
                stack.pop()
                stack[-1].children.append(_make_block(top, val, source))
            elif top.kind == "root":
                line, col, _ = location_of(text, pos)
                warnings.append(f"{name}:{line}:{col}: '}}}}' without a matching '{{{{' was kept as text "
                                f"(write \\}}}} to silence this)")
                top.children.append(Text("}}" if val is None else "}}" + _sep_source(val)))
            else:
                raise _err(source, f"'}}}}' found while {_OPENER[top.kind]} from line {_line(source, top.pos)} is open",
                           pos, hint=f"close it with {_CLOSER[top.kind]} first")
        elif kind == TAG:
            kw, arg = val
            if kw == "#":
                continue
            if kw in ("IF", "ELIF"):
                if not arg:
                    raise _err(source, f"{kw} needs a condition", pos, hint="e.g. {{ IF $$age >= 18 }}")
                expr = parse_expr(arg, arg_offset(pos, arg), text, name)
                if kw == "IF":
                    f = _Frame("if", pos)
                    f.branches.append((expr, f.children))
                    stack.append(f)
                else:
                    if top.kind != "if":
                        raise _err(source, "ELIF without IF", pos)
                    if top.orelse is not None:
                        raise _err(source, "ELIF after ELSE", pos, hint="ELSE must be the last branch")
                    top.children = []
                    top.branches.append((expr, top.children))
            elif kw == "ELSE":
                if top.kind != "if":
                    raise _err(source, "ELSE without IF", pos)
                if top.orelse is not None:
                    raise _err(source, "second ELSE in the same IF", pos)
                top.children = top.orelse = []
            elif kw == "ENDIF":
                if top.kind != "if":
                    raise _err(source, "ENDIF without IF", pos, hint=_open_hint(stack, source))
                stack.pop()
                stack[-1].children.append(If(top.branches, top.orelse, source, top.pos))
            elif kw == "FOR":
                m = _FOR.match(arg)
                if not m:
                    raise _err(source, "malformed FOR", pos, hint='write {{ FOR item IN $$items }} or {{ FOR i IN 1...10 SEP ", " }}')
                var, it, sep = m.group(1), m.group(2).strip(), m.group(3)
                if _BARE.match(it):
                    it = "$$" + it
                expr = parse_expr(it, arg_offset(pos, m.group(2).strip()), text, name)
                sep_s = _STR_ESC.sub(lambda e: {"n": "\n", "t": "\t", "f": "\f"}.get(e.group(1), e.group(1)),
                                     sep[1:-1]) if sep else ""
                stack.append(_Frame("for", pos, (var, expr, sep_s)))
            elif kw == "ENDFOR":
                if top.kind != "for":
                    raise _err(source, "ENDFOR without FOR", pos, hint=_open_hint(stack, source))
                stack.pop()
                var, expr, sep_s = top.data
                stack[-1].children.append(For(var, expr, sep_s, top.children, source, top.pos))
            elif kw == "SET":
                m = _SET.match(arg)
                if not m:
                    raise _err(source, "malformed SET", pos, hint="write {{ SET name = $$other.upper }}")
                rhs = m.group(2).strip()
                stack[-1].children.append(Set(m.group(1), parse_expr(rhs, arg_offset(pos, rhs), text, name), source))
            elif kw == "INCLUDE":
                m = _INCLUDE.match(arg.strip())
                if not m:
                    raise _err(source, "malformed INCLUDE", pos, hint='write {{ INCLUDE "header.tmpl" }}')
                target = next(g for g in m.groups() if g is not None)
                if loader is None:
                    raise _err(source, "INCLUDE is not available here", pos,
                               hint="pass a loader (the CLI resolves files relative to the template)")
                try:
                    inc_text, inc_name = loader(target, name)
                except SanstrError as e:
                    raise _err(source, f"cannot include {target!r}: {e.message}", pos, e.hint)
                if inc_name in _stack or inc_name == name:
                    chain = " → ".join(_stack + (name, inc_name))
                    raise _err(source, f"include cycle: {chain}", pos)
                stack[-1].children.extend(parse(inc_text, inc_name, loader, _stack + (name,), warnings))
    if len(stack) > 1:
        f = stack[-1]
        raise _err(source, f"{_OPENER[f.kind]} opened here is never closed", f.pos,
                   hint=f"add {_CLOSER[f.kind]}" + (" (or escape a literal brace pair as \\{{)" if f.kind == "block" else ""))
    return root.children


def _open_hint(stack: List[_Frame], source: Source) -> Optional[str]:
    top = stack[-1]
    if top.kind == "root":
        return None
    return f"the innermost open construct is {_OPENER[top.kind]} from line {_line(source, top.pos)}"


def _sep_source(sep: str) -> str:
    inv = {"\n": "\\n", "\t": "\\t", "\f": "\\f", " ": "\\s", "": "\\0"}
    return inv.get(sep, "[[" + sep + "]]")


def _make_block(frame: _Frame, sep: Optional[str], source: Source) -> Block:
    children = frame.children
    if children and isinstance(children[0], Text):
        children[0] = Text(children[0].s.lstrip())
    if children and isinstance(children[-1], Text):
        children[-1] = Text(children[-1].s.rstrip())
    children = [c for c in children if not (isinstance(c, Text) and not c.s)]
    names: List[str] = []
    splits = {}
    _collect(children, set(), names, splits)
    seen: SetT[str] = set()
    refs = []
    for n in names:
        if n not in seen:
            seen.add(n)
            refs.append((n, plural_candidates(n)))
    return Block(children, sep, refs, splits, source, frame.pos)


def _spec_names(spec: VarSpec, bound: SetT[str], out: List[str]) -> None:
    for n in spec.names():
        if n not in bound:
            out.append(n)


def _collect(nodes: Sequence[Node], bound: SetT[str], out: List[str], splits: dict) -> None:
    """Free references of a block body (not descending into nested blocks)."""
    bound = set(bound)
    for n in nodes:
        if isinstance(n, Var):
            if n.spec.split is not None and not n.spec.segs:
                n.directive = True
                splits[n.spec.name] = n.spec.split
            _spec_names(n.spec, bound, out)
        elif isinstance(n, If):
            for cond, body in n.branches:
                for spec in expr_refs(cond):
                    _spec_names(spec, bound, out)
                _collect(body, bound, out, splits)
            if n.orelse:
                _collect(n.orelse, bound, out, splits)
        elif isinstance(n, For):
            for spec in expr_refs(n.expr):
                _spec_names(spec, bound, out)
            _collect(n.children, bound | {n.var, "loop"}, out, splits)
        elif isinstance(n, Set):
            for spec in expr_refs(n.expr):
                _spec_names(spec, bound, out)
            bound.add(n.name)
