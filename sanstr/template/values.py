"""Value model shared by the renderer, the filters and the expression evaluator.

sanstr is dynamically typed, with a small set of total coercions:

* ``to_text``   — how a value prints;
* ``to_number`` — int/float, or None when the value is not numeric;
* ``as_items``  — how a value iterates (lists as-is, text by lines);
* ``truthy``    — how a value tests in IF.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, List, Optional


class Undefined:
    """A reference to a variable that does not exist.

    In lenient mode it renders as its own source text, which keeps mistakes
    visible in the output instead of silently producing blanks.
    """

    __slots__ = ("source",)

    def __init__(self, source: str = "") -> None:
        self.source = source

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return f"Undefined({self.source!r})"


UNDEFINED = Undefined()


class _Missing:
    __slots__ = ()


MISSING = _Missing()

_INT = re.compile(r"[+-]?\d+\Z")
_FLOAT = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?\Z|[+-]?\d+[eE][+-]?\d+\Z")
_FALSY = frozenset(("", "false", "no", "off", "0"))


def to_text(v: Any) -> str:
    if isinstance(v, str):
        return v
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) < 2**53 else repr(v)
    if isinstance(v, Undefined):
        return v.source
    if isinstance(v, (list, tuple, range)):
        return ", ".join(to_text(x) for x in v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, Mapping):
        return json.dumps(dict(v), ensure_ascii=False, default=str)
    return str(v)


def to_number(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        s = v.strip()
        if _INT.match(s):
            return int(s)
        if _FLOAT.match(s):
            return float(s)
    return None


def as_items(v: Any, delimiter: Optional[str] = None) -> List[Any]:
    if isinstance(v, (list, tuple, range)):
        return v if isinstance(v, (list, range)) else list(v)
    if isinstance(v, Undefined) or v is None:
        return []
    if isinstance(v, Mapping):
        return [{"key": k, "value": x} for k, x in v.items()]
    if isinstance(v, str):
        if delimiter is None:
            return [s.strip() for s in v.splitlines() if s.strip()]
        if delimiter == "":
            return list(v)
        return [s.strip() for s in v.split(delimiter) if s.strip()]
    return [v]


def truthy(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() not in _FALSY
    if isinstance(v, Undefined):
        return False
    return bool(v)
