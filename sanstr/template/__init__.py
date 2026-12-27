"""The sanstr template language: compile once, render many times.

>>> from sanstr.template import Template
>>> Template("{{ Hello $$name! }}").render(names=["Ada", "Alan"])
'Hello Ada!\\nHello Alan!'

Pipeline::

    source ──lexer (regular)──▶ tokens ──LL(1) PDA parser──▶ node tree ──render──▶ text
"""

from __future__ import annotations

import posixpath
from functools import lru_cache
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..errors import PlanError, RenderError
from .lexer import tokenize
from .nodes import Block, Context, For, If, Node, Scope, Set, Text, Var, builtin_scope, render_all
from .parser import Loader, parse

__all__ = ["Template", "compile_template", "render", "Document"]

Document = Tuple[Optional[str], str]


class Template:
    """A compiled template."""

    def __init__(self, source: str, name: str = "<template>", loader: Optional[Loader] = None,
                 strict: bool = False) -> None:
        self.source = source
        self.name = name
        self.strict = strict
        self.warnings: List[str] = []
        self.nodes: List[Node] = parse(source, name, loader, warnings=self.warnings)
        self.last_undefined: Dict[str, int] = {}

    # -- rendering ----------------------------------------------------------
    def _run(self, variables: Optional[Mapping[str, Any]], strict: Optional[bool], kw: Dict[str, Any]):
        data: Mapping[str, Any] = variables if variables is not None else {}
        if kw:
            data = {**data, **kw}
        ctx = Context(self.strict if strict is None else strict)
        scope = Scope({}, Scope(data, builtin_scope()))
        out: List[str] = []
        render_all(self.nodes, ctx, scope, out)
        self.last_undefined = ctx.undefined
        return "".join(out), ctx

    def render(self, variables: Optional[Mapping[str, Any]] = None, *, strict: Optional[bool] = None,
               **kw: Any) -> str:
        """Render to a string.  ``strict=True`` turns undefined variables into errors."""
        return self._run(variables, strict, kw)[0]

    def render_documents(self, variables: Optional[Mapping[str, Any]] = None, *,
                         filename: Optional[str] = None, strict: Optional[bool] = None,
                         **kw: Any) -> List[Document]:
        """Split output on form feeds (blocks ending in ``}}\\f``) into documents.

        ``filename`` is itself a template, rendered in the scope of the
        iteration that produced each document (so ``$$env.conf`` or
        ``report-$$loop.index.txt`` work).  Names are validated to stay
        relative and inside the output directory.
        """
        text, ctx = self._run(variables, strict, kw)
        docs = text.split("\f")
        if len(docs) > 1 and not docs[-1].strip():   # text after the final form feed is only layout
            docs.pop()
        if filename is None:
            return [(None, d) for d in docs]
        name_t = compile_template(filename, "--filename")
        scopes = ctx.doc_scopes if len(ctx.doc_scopes) == len(docs) else None
        out: List[Document] = []
        seen: Dict[str, int] = {}
        for i, d in enumerate(docs):
            if scopes is not None:
                nctx = Context(True)
                buf: List[str] = []
                render_all(name_t.nodes, nctx, scopes[i], buf)
                fname = "".join(buf)
            else:
                fname = name_t.render(variables, loop={"index": i + 1, "index0": i, "length": len(docs)}, **kw)
            fname = safe_relative(fname.strip())
            if fname in seen:
                raise PlanError(f"documents {seen[fname] + 1} and {i + 1} would both be written to {fname!r}",
                                hint="make --filename unique per document, e.g. add $$loop.index")
            seen[fname] = i
            out.append((fname, d))
        return out

    # -- introspection ------------------------------------------------------
    def references(self) -> List[str]:
        """Names of variables the template reads (in order of first use)."""
        out: List[str] = []
        _walk_refs(self.nodes, out)
        return list(dict.fromkeys(out))

    def dump(self) -> str:
        """Indented parse tree (``sanstr explain template``)."""
        lines: List[str] = []
        _dump(self.nodes, 0, lines)
        return "\n".join(lines)

    def tokens(self) -> List[list]:
        return tokenize(self.source, self.name)


def safe_relative(name: str) -> str:
    if not name:
        raise PlanError("an output file name rendered empty")
    p = PurePosixPath(name.replace("\\", "/"))
    if p.is_absolute() or PureWindowsPath(name).drive or ".." in p.parts:
        raise PlanError(f"output file name {name!r} must stay inside the output directory",
                        hint="use a relative name without '..'")
    return posixpath.normpath(str(p))


def _walk_refs(nodes: Sequence[Node], out: List[str]) -> None:
    from .expr import expr_refs

    for n in nodes:
        if isinstance(n, Var):
            out.extend(n.spec.names())
        elif isinstance(n, Block):
            _walk_refs(n.children, out)
        elif isinstance(n, If):
            for cond, body in n.branches:
                out.extend(nm for s in expr_refs(cond) for nm in s.names())
                _walk_refs(body, out)
            if n.orelse:
                _walk_refs(n.orelse, out)
        elif isinstance(n, For):
            out.extend(nm for s in expr_refs(n.expr) for nm in s.names())
            _walk_refs(n.children, out)
        elif isinstance(n, Set):
            out.extend(nm for s in expr_refs(n.expr) for nm in s.names())


def _dump(nodes: Sequence[Node], depth: int, lines: List[str]) -> None:
    from .expr import to_source

    pad = "  " * depth
    for n in nodes:
        if isinstance(n, Text):
            lines.append(f"{pad}Text {n.s!r}")
        elif isinstance(n, Var):
            extra = []
            if n.spec.segs:
                extra.append("steps=" + ",".join(
                    (s.ident if s.filter else f"key:{s.ident}") for s in n.spec.segs))
            if n.spec.arith:
                extra.append("arith=" + "".join(a[2] for a in n.spec.arith))
            if n.directive:
                extra.append(f"split-directive={n.spec.split!r}")
            lines.append(f"{pad}Var {n.spec.name} " + " ".join(extra))
        elif isinstance(n, Block):
            it = ", ".join(f"{s}←{'|'.join(p[:2])}…" for s, p in n.refs)
            lines.append(f"{pad}Block sep={n.sep!r} may-iterate=[{it}]")
            _dump(n.children, depth + 1, lines)
        elif isinstance(n, If):
            for i, (cond, body) in enumerate(n.branches):
                lines.append(f"{pad}{'IF' if i == 0 else 'ELIF'} {to_source(cond)}")
                _dump(body, depth + 1, lines)
            if n.orelse is not None:
                lines.append(f"{pad}ELSE")
                _dump(n.orelse, depth + 1, lines)
        elif isinstance(n, For):
            lines.append(f"{pad}FOR {n.var} IN {to_source(n.expr)} SEP {n.sep!r}")
            _dump(n.children, depth + 1, lines)
        elif isinstance(n, Set):
            lines.append(f"{pad}SET {n.name} = {to_source(n.expr)}")


@lru_cache(maxsize=256)
def compile_template(source: str, name: str = "<template>") -> Template:
    """Compile with memoisation (templates without INCLUDE)."""
    return Template(source, name)


def render(source: str, variables: Optional[Mapping[str, Any]] = None, **kw: Any) -> str:
    """One-shot convenience: compile (cached) and render."""
    return compile_template(source).render(variables, **kw)
