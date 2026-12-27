"""Declaration files: ``name = value`` variables for templates.

The format is a *regular* language (Chomsky type 3).  It is parsed in one
left-to-right pass by a two-state line machine::

    NORMAL --(line opens a ''' block)--> BLOCK --(closing line)--> NORMAL

and every NORMAL line is classified by a single anchored regular expression
(effectively one DFA run per line).  No backtracking across lines, no
recursion, O(total length) time.

Value forms::

    name = "double \\"quoted\\" with \\n escapes"
    name = 'single quoted, raw'
    name = '''raw, spaces kept'''
    name = ''''                      # multi-line block (also ''' or \"\"\" alone)
    line one
    line two
    '''
    name = [red, green, "light blue"]   # list
    name = 1...10        name = 01...12      (zero-padded)
    name = a...z         name = 2024-01-01...2024-01-07
    name = 0...100 step 25                  (any range accepts a step)
    name = 42  /  3.14  /  true  /  bare words   # inline comments allowed
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union

from .errors import DeclarationError

MAX_RANGE = 5_000_000

_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_LINE = re.compile(r"\s*(?P<name>" + _NAME + r")\s*=\s*(?P<value>.*?)\s*\Z", re.DOTALL)
_BLOCK_OPEN = re.compile(r"(?:''''|'''|\"\"\")\Z")
_TRIPLE = re.compile(r"('''|\"\"\")(?P<body>.*)\1\Z", re.DOTALL)
_INT = re.compile(r"[+-]?\d+\Z")
_FLOAT = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?\Z")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_RANGE = re.compile(r"(?P<a>\S+?)\s*\.\.\.\s*(?P<b>\S+?)(?:\s+(?:step|by)\s+(?P<step>[+-]?\d+))?\Z")
_LIST_ITEM = re.compile(r'\s*("(?:[^"\\]|\\.)*"|\'[^\']*\'|[^,]*)\s*(,|\Z)')
_INLINE_COMMENT =re.compile(r"\s+(?:#|//).*\Z")
_DQ_ESCAPE = re.compile(r"\\(.)")
_DQ_MAP = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", '"': '"', "'": "'", "f": "\f"}


def _err(msg: str, source: str, lineno: int, line: str, col: int = 1, hint: Optional[str] = None):
    return DeclarationError(msg, source=source, line=lineno, col=col, snippet=line, hint=hint)


def parse_value(raw: str, *, source: str = "<value>", lineno: int = 1, line: str = "") -> Any:
    """Parse one right-hand side (single-line forms only)."""
    v = raw
    if not v:
        return ""
    c = v[0]
    if c == '"':
        if len(v) < 2 or not v.endswith('"') or v.endswith('\\"') and not v.endswith('\\\\"'):
            raise _err("unterminated double-quoted string", source, lineno, line or raw, hint='close it with "')
        return _DQ_ESCAPE.sub(lambda m: _DQ_MAP.get(m.group(1), "\\" + m.group(1)), v[1:-1])
    m = _TRIPLE.match(v)
    if m:
        return m.group("body")
    if c == "'":
        if len(v) < 2 or not v.endswith("'"):
            raise _err("unterminated single-quoted string", source, lineno, line or raw, hint="close it with '")
        return v[1:-1]
    if c == "[":
        if not v.endswith("]"):
            raise _err("unterminated list", source, lineno, line or raw, hint="close it with ]")
        return _parse_list(v[1:-1], source, lineno, line or raw)
    v = _INLINE_COMMENT.sub("", v)
    if "..." in v:
        r = _RANGE.match(v)
        if r:
            return parse_range(r.group("a"), r.group("b"), r.group("step"), source=source, lineno=lineno, line=line or raw)
    return _scalar(v)


def _scalar(v: str) -> Any:
    if _INT.match(v):
        return int(v)
    if _FLOAT.match(v):
        return float(v)
    low = v.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    return v


def _parse_list(body: str, source: str, lineno: int, line: str) -> List[Any]:
    items: List[Any] = []
    if not body.strip():
        return items
    pos = 0
    while True:
        m = _LIST_ITEM.match(body, pos)
        items.append(parse_value(m.group(1).strip(), source=source, lineno=lineno, line=line))
        if not m.group(2):
            return items
        pos = m.end()


def parse_range(a: str, b: str, step: Optional[str] = None, *, source: str = "<value>", lineno: int = 1, line: str = ""):
    """``a...b`` for integers, zero-padded integers, characters and ISO dates."""
    st = int(step) if step else None
    if st == 0:
        raise _err("range step cannot be 0", source, lineno, line)
    if _INT.match(a) and _INT.match(b):
        lo, hi = int(a), int(b)
        s = st if st is not None else (1 if hi >= lo else -1)
        if (hi - lo) * s < 0:
            raise _err(f"step {s} never reaches {b} from {a}", source, lineno, line)
        n = abs(hi - lo) // abs(s) + 1
        if n > MAX_RANGE:
            raise _err(f"range has {n} items (limit {MAX_RANGE})", source, lineno, line)
        padded = any(len(x.lstrip("+-")) > 1 and x.lstrip("+-").startswith("0") for x in (a, b))
        r = range(lo, hi + (1 if s > 0 else -1), s)
        if padded:
            width = max(len(a.lstrip("+-")), len(b.lstrip("+-")))
            return [("-" if i < 0 else "") + str(abs(i)).zfill(width) for i in r]
        return r
    if _DATE.match(a) and _DATE.match(b):
        try:
            d0, d1 = date.fromisoformat(a), date.fromisoformat(b)
        except ValueError as e:
            raise _err(f"invalid date in range: {e}", source, lineno, line)
        s = st if st is not None else (1 if d1 >= d0 else -1)
        n = abs((d1 - d0).days) // abs(s) + 1
        if n > MAX_RANGE:
            raise _err(f"range has {n} items (limit {MAX_RANGE})", source, lineno, line)
        return [(d0 + timedelta(days=i * s)).isoformat() for i in range(n) if (d1 - d0).days * s >= 0]
    if len(a) == 1 and len(b) == 1:
        lo, hi = ord(a), ord(b)
        s = st if st is not None else (1 if hi >= lo else -1)
        return [chr(i) for i in range(lo, hi + (1 if s > 0 else -1), s)]
    raise _err(
        f"cannot make a range from {a!r} to {b!r}",
        source, lineno, line,
        hint="ranges work for integers (1...10, 01...12), single characters (a...z) and dates (2024-01-01...2024-01-31)",
    )


def parse_declarations(text: str, source: str = "<declarations>") -> Dict[str, Any]:
    """Parse declaration text into an ordered ``{name: value}`` dict."""
    out: Dict[str, Any] = {}
    lines = text.splitlines()
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        lineno = i + 1
        i += 1
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue
        m = _LINE.match(line)
        if not m:
            col = len(line) - len(line.lstrip()) + 1
            hint = "declarations look like: name = value"
            if "=" in line:
                hint = "names must start with a letter or '_' and contain only letters, digits and '_'"
            raise _err("expected 'name = value'", source, lineno, line, col, hint)
        name, value = m.group("name"), m.group("value")
        if _BLOCK_OPEN.match(value):
            closer = '"""' if value == '"""' else "'''"
            body: List[str] = []
            while i < n:
                bl = lines[i]
                i += 1
                rs = bl.rstrip()
                if rs.endswith(closer):
                    head = rs[: -len(closer)]
                    if head.strip():
                        body.append(head)
                    break
                body.append(bl)
            else:
                raise _err(
                    "unterminated multi-line string", source, lineno, line, line.find(value) + 1,
                    hint=f"close the block with a line containing only {closer}",
                )
            out[name] = "\n".join(body)
            continue
        out[name] = parse_value(value, source=source, lineno=lineno, line=line)
    return out


def parse_assignment(text: str) -> Dict[str, Any]:
    """Parse a command-line ``-D name=value``."""
    if "=" not in text:
        raise DeclarationError(f"expected name=value, got {text!r}", hint="example: -D name=Alice")
    return parse_declarations(text, source="-D")


DECLARATION_SUFFIXES = {".json"}


def load_file(path: Union[str, Path]) -> Dict[str, Any]:
    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise DeclarationError(f"declaration file is not UTF-8 text: {e}", source=str(p))
    except OSError as e:
        raise DeclarationError(f"cannot read declaration file: {e.strerror}", source=str(p))
    if p.suffix.lower() == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise DeclarationError(e.msg, source=str(p), line=e.lineno, col=e.colno)
        if not isinstance(data, dict):
            raise DeclarationError("a JSON declaration file must contain an object at the top level", source=str(p))
        return data
    return parse_declarations(raw, source=str(p))


def load(paths: Iterable[Union[str, Path]]) -> Dict[str, Any]:
    """Load files and directories (recursively, in sorted order); later wins."""
    out: Dict[str, Any] = {}
    for path in paths:
        p = Path(path)
        if p.is_dir():
            files = sorted(
                f for f in p.rglob("*")
                if f.is_file() and not any(part.startswith(".") for part in f.relative_to(p).parts)
            )
            for f in files:
                out.update(load_file(f))
        elif p.is_file():
            out.update(load_file(p))
        else:
            raise DeclarationError(f"declaration path not found: {p}")
    return out
