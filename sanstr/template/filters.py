"""The filter library: ``$$value.filter[arg]`` and ``$$value | filter[arg]``.

Filters are registered in :data:`FILTERS` with :func:`register`.  Each has

* ``prepare(raw_arg) -> arg`` — runs once at *compile* time, so argument
  errors are reported with a location and regexes are compiled only once;
* ``apply(value, arg) -> value`` — runs at render time.

Filters declared ``kind="str"`` work on text and are mapped element-wise
over lists, so ``$$names.upper`` upper-cases every name.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import shlex
import textwrap
import urllib.parse
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional, Sequence

from .. import text as T
from ..errors import TemplateSyntaxError
from ..escape import escape as _sanstr_escape
from .values import UNDEFINED, Undefined, as_items, to_number, to_text


@dataclass
class Filter:
    name: str
    apply: Callable[[Any, Any], Any]
    prepare: Callable[[Optional[str]], Any]
    kind: str  # "str" (mapped over lists) or "any"
    doc: str
    signature: str


FILTERS: Dict[str, Filter] = {}


def _no_arg(name: str):
    def prep(raw: Optional[str]):
        if raw is not None and raw != "":
            raise TemplateSyntaxError(f"filter '{name}' takes no argument")
        return None
    return prep


def _raw(name: str, required: bool = True, default: Optional[str] = None):
    def prep(raw: Optional[str]):
        if raw is None:
            if required:
                raise TemplateSyntaxError(f"filter '{name}' needs an argument: {name}[...]")
            return default
        return _unescape_arg(raw)
    return prep


def _int(name: str, required: bool = True, default: int = 0):
    def prep(raw: Optional[str]):
        if raw is None or raw.strip() == "":
            if required:
                raise TemplateSyntaxError(f"filter '{name}' needs a number: {name}[3]")
            return default
        try:
            return int(raw.strip())
        except ValueError:
            raise TemplateSyntaxError(f"filter '{name}' needs an integer argument, got {raw!r}")
    return prep


def _num(name: str):
    def prep(raw: Optional[str]):
        n = to_number((raw or "").strip())
        if n is None:
            raise TemplateSyntaxError(f"filter '{name}' needs a number: {name}[2]")
        return n
    return prep


_ARG_ESC = re.compile(r"\\([\[\]\\nt])")


def _unescape_arg(raw: str) -> str:
    return _ARG_ESC.sub(lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), raw)


def register(name: str, *aliases: str, prepare=None, kind: str = "str", signature: str = ""):
    """Decorator registering ``fn(value, arg)`` as a filter."""
    def deco(fn: Callable[[Any, Any], Any]):
        f = Filter(name, fn, prepare or _no_arg(name), kind, (fn.__doc__ or "").strip(), signature or name)
        FILTERS[name] = f
        for a in aliases:
            FILTERS[a] = f
        return fn
    return deco


def apply_filter(f: Filter, value: Any, arg: Any) -> Any:
    if isinstance(value, Undefined) and f.name != "default":
        return value
    if f.kind == "str" and isinstance(value, (list, tuple, range)):
        return [f.apply(to_text(v), arg) for v in value]
    return f.apply(to_text(value) if f.kind == "str" else value, arg)


# --- case ------------------------------------------------------------------
register("lower")(lambda v, a: v.lower())
register("upper")(lambda v, a: v.upper())
register("title")(lambda v, a: T.title(v))
register("capitalize", "cap")(lambda v, a: v[:1].upper() + v[1:])
register("sentence")(lambda v, a: T.sentence(v))
register("swapcase")(lambda v, a: v.swapcase())
register("camel")(lambda v, a: T.camel(v))
register("pascal")(lambda v, a: T.pascal(v))
register("snake")(lambda v, a: T.snake(v))
register("kebab")(lambda v, a: T.kebab(v))
register("constant", "screaming")(lambda v, a: T.constant(v))
register("slug")(lambda v, a: T.slug(v))

# --- whitespace and shape --------------------------------------------------
register("trim", "strip")(lambda v, a: v.strip())
register("ltrim")(lambda v, a: v.lstrip())
register("rtrim")(lambda v, a: v.rstrip())
register("ljust", "pad", prepare=_int("ljust"), signature="ljust[width]")(lambda v, a: v.ljust(a))
register("rjust", prepare=_int("rjust"), signature="rjust[width]")(lambda v, a: v.rjust(a))
register("center", prepare=_int("center"), signature="center[width]")(lambda v, a: v.center(a))
register("zfill", prepare=_int("zfill"), signature="zfill[width]")(lambda v, a: v.zfill(a))
register("repeat", prepare=_int("repeat"), signature="repeat[n]")(lambda v, a: v * max(a, 0))
register("indent", prepare=_int("indent", False, 4), signature="indent[n=4]")(
    lambda v, a: textwrap.indent(v, " " * a))
register("wrap", prepare=_int("wrap", False, 72), signature="wrap[width=72]")(
    lambda v, a: "\n".join(textwrap.fill(p, a) for p in v.split("\n")))


@register("truncate", prepare=_int("truncate"), signature="truncate[n]")
def _truncate(v: str, n: int) -> str:
    """Cut to n characters, ending with '…' when shortened."""
    return v if len(v) <= n else v[: max(n - 1, 0)] + "…"


# --- sequences ---------------------------------------------------------------


@register("len", "length", kind="any")
def _len(v: Any, a: Any) -> int:
    """Characters in a string, items in a list."""
    if isinstance(v, (list, tuple, range, dict)):
        return len(v)
    return len(to_text(v))


@register("count", kind="any")
def _count(v: Any, a: Any) -> int:
    """Items: list length, or non-empty lines of a string."""
    return len(as_items(v))


def _prep_slice(raw: Optional[str]):
    if raw is None:
        raise TemplateSyntaxError("slice needs bounds: slice[start:end]")
    parts = raw.split(":")
    if len(parts) > 3:
        raise TemplateSyntaxError(f"bad slice {raw!r}; use slice[start:end:step]")
    try:
        nums = [int(p) if p.strip() else None for p in parts]
    except ValueError:
        raise TemplateSyntaxError(f"slice bounds must be integers, got {raw!r}")
    if len(nums) == 1:
        return slice(nums[0], None)
    return slice(*nums)


@register("slice", kind="any", prepare=_prep_slice, signature="slice[start:end:step]")
def _slice(v: Any, s: slice) -> Any:
    """Substring or sub-list; negative indexes count from the end."""
    if isinstance(v, (list, tuple, range)):
        return list(v[s])
    return to_text(v)[s]


@register("at", "nth", kind="any", prepare=_int("at"), signature="at[i]")
def _at(v: Any, i: int) -> Any:
    """Item (or character) at index i."""
    seq = v if isinstance(v, (list, tuple, range)) else as_items(v) if "\n" in to_text(v) else to_text(v)
    try:
        return seq[i]
    except IndexError:
        return ""


register("first", kind="any")(lambda v, a: _at(v, 0))
register("last", kind="any")(lambda v, a: _at(v, -1))


@register("reverse", kind="any")
def _reverse(v: Any, a: Any) -> Any:
    """Reverse a list, or the characters of a string."""
    if isinstance(v, (list, tuple, range)):
        return list(v)[::-1]
    return to_text(v)[::-1]


@register("sort", kind="any")
def _sort(v: Any, a: Any) -> List[Any]:
    """Sort items (numbers numerically, otherwise as text)."""
    items = as_items(v)
    nums = [to_number(x) for x in items]
    if items and all(n is not None for n in nums):
        return [x for _, x in sorted(zip(nums, items), key=lambda t: t[0])]
    return sorted(items, key=to_text)


register("unique", kind="any")(lambda v, a: list(dict.fromkeys(to_text(x) for x in as_items(v))))
register("lines", kind="any")(lambda v, a: as_items(v))
register("words")(lambda v, a: v.split())
register("chars")(lambda v, a: list(v))


@register("split", kind="any", prepare=_raw("split", False, None), signature="split[sep]")
def _split(v: Any, sep: Optional[str]) -> List[str]:
    """Split text on sep (whitespace if omitted)."""
    s = to_text(v)
    return s.split(sep) if sep else s.split()


@register("join", kind="any", prepare=_raw("join", False, ""), signature="join[sep]")
def _join(v: Any, sep: str) -> str:
    """Join items with sep."""
    return sep.join(to_text(x) for x in as_items(v))


# --- search & replace (reuses the replacement and regex engines) ------------


def _prep_replace(raw: Optional[str]):
    from ..engines.replace import split_rule

    if raw is None:
        raise TemplateSyntaxError("replace needs a rule: replace[old->new]")
    return split_rule(raw, strip=False)


@register("replace", prepare=_prep_replace, signature="replace[old->new]")
def _replace(v: str, rule) -> str:
    """Replace every occurrence of old with new."""
    return v.replace(rule[0], rule[1])


def _prep_regex(raw: Optional[str]):
    if raw is None:
        raise TemplateSyntaxError("regex needs a pattern: regex[(\\w+)@]")
    try:
        return re.compile(raw)
    except re.error as e:
        raise TemplateSyntaxError(f"invalid regular expression {raw!r}: {e}")


@register("regex", "extract", prepare=_prep_regex, signature="regex[pattern]")
def _regex(v: str, rx) -> str:
    """First match: group 1 if the pattern has groups, else the whole match."""
    m = rx.search(v)
    if not m:
        return ""
    return m.group(1) if rx.groups else m.group(0)


def _prep_resub(raw: Optional[str]):
    from ..engines.replace import split_rule

    if raw is None:
        raise TemplateSyntaxError("resub needs a rule: resub[pattern->replacement]")
    pat, rep = split_rule(raw, strip=False)
    try:
        return re.compile(pat), rep
    except re.error as e:
        raise TemplateSyntaxError(f"invalid regular expression {pat!r}: {e}")


@register("resub", prepare=_prep_resub, signature="resub[pattern->repl]")
def _resub(v: str, arg) -> str:
    """Regex substitution (\\1 or \\g<name> in the replacement)."""
    return arg[0].sub(arg[1], v)


@register("default", "or", kind="any", prepare=_raw("default", False, ""), signature="default[fallback]")
def _default(v: Any, fallback: str) -> Any:
    """Fallback when the value is undefined or empty."""
    if isinstance(v, Undefined) or v is None or v == "" or v == []:
        return fallback
    return v


# --- numbers ------------------------------------------------------------------


def _numeric(fn):
    def apply(v: Any, a: Any) -> Any:
        n = to_number(v)
        if n is None:
            return v
        r = fn(n, a)
        return int(r) if isinstance(r, float) and r.is_integer() and abs(r) < 2**53 else r
    return apply


register("add", "plus", kind="any", prepare=_num("add"), signature="add[n]")(_numeric(lambda n, a: n + a))
register("sub", "minus", kind="any", prepare=_num("sub"), signature="sub[n]")(_numeric(lambda n, a: n - a))
register("mul", "times", kind="any", prepare=_num("mul"), signature="mul[n]")(_numeric(lambda n, a: n * a))
register("div", kind="any", prepare=_num("div"), signature="div[n]")(_numeric(lambda n, a: n / a if a else n))
register("mod", kind="any", prepare=_num("mod"), signature="mod[n]")(_numeric(lambda n, a: n % a if a else n))
register("abs", kind="any")(_numeric(lambda n, a: abs(n)))
register("round", kind="any", prepare=_int("round", False, 0), signature="round[digits=0]")(
    _numeric(lambda n, a: round(n, a)))
register("int", kind="any")(lambda v, a: int(to_number(v) or 0))
register("float", kind="any")(lambda v, a: float(to_number(v) or 0))


@register("commas", kind="any")
def _commas(v: Any, a: Any) -> Any:
    """Thousands separators: 1234567 → 1,234,567."""
    n = to_number(v)
    return v if n is None else f"{n:,}"


# --- dates ----------------------------------------------------------------


@register("date", kind="any", prepare=_raw("date", False, "%Y-%m-%d"), signature="date[strftime format]")
def _date(v: Any, fmt: str) -> str:
    """Format an ISO date/datetime (or 'now'/'today') with strftime codes."""
    if isinstance(v, (date, datetime)):
        d = v
    else:
        s = to_text(v).strip()
        if s.lower() in ("now", "today"):
            d = datetime.now()
        else:
            try:
                d = datetime.fromisoformat(s)
            except ValueError:
                return s
    return d.strftime(fmt)


# --- encodings ----------------------------------------------------------------
register("json", kind="any")(lambda v, a: json.dumps(v if not isinstance(v, range) else list(v), ensure_ascii=False))
register("quote", "shell")(lambda v, a: shlex.quote(v))
register("html")(lambda v, a: html.escape(v))
register("url")(lambda v, a: urllib.parse.quote(v, safe=""))
register("b64")(lambda v, a: base64.b64encode(v.encode()).decode("ascii"))
register("sha256")(lambda v, a: hashlib.sha256(v.encode()).hexdigest())
register("md5")(lambda v, a: hashlib.md5(v.encode(), usedforsecurity=False).hexdigest())
register("escape")(lambda v, a: _sanstr_escape(v))

# --- paths ---------------------------------------------------------------------
register("basename")(lambda v, a: os.path.basename(v))
register("dirname")(lambda v, a: os.path.dirname(v))
register("stem")(lambda v, a: os.path.splitext(os.path.basename(v))[0])
register("ext")(lambda v, a: os.path.splitext(v)[1])


_DOCS = {
    "lower": "lowercase", "upper": "UPPERCASE", "title": "Title Case Each Word",
    "capitalize": "First letter upper, rest unchanged", "sentence": "Sentence case.",
    "swapcase": "sWAP cASE", "camel": "camelCase (splits on case, digits, separators)",
    "pascal": "PascalCase", "snake": "snake_case", "kebab": "kebab-case", "constant": "CONSTANT_CASE",
    "slug": "ascii-lowercase-hyphenated, safe for URLs and file names",
    "trim": "Strip surrounding whitespace", "ltrim": "Strip leading whitespace",
    "rtrim": "Strip trailing whitespace", "ljust": "Pad on the right to width", "rjust": "Pad on the left to width",
    "center": "Center within width", "zfill": "Pad with leading zeros", "repeat": "Repeat n times",
    "indent": "Indent every line by n spaces", "wrap": "Re-wrap paragraphs to width",
    "first": "First item (or character)", "last": "Last item (or character)",
    "unique": "Items with duplicates removed (order kept)", "lines": "Non-empty lines as a list",
    "words": "Whitespace-separated words as a list", "chars": "Characters as a list",
    "add": "Add n", "sub": "Subtract n", "mul": "Multiply by n", "div": "Divide by n", "mod": "Remainder mod n",
    "abs": "Absolute value", "round": "Round to digits", "int": "Convert to integer", "float": "Convert to float",
    "json": "JSON encoding", "quote": "Quote for a POSIX shell", "html": "Escape HTML special characters",
    "url": "Percent-encode for URLs", "b64": "Base64 encode", "sha256": "SHA-256 hex digest",
    "md5": "MD5 hex digest (not for security)", "escape": "Escape sanstr syntax so it renders literally",
    "basename": "Last path component", "dirname": "Path without its last component",
    "stem": "File name without extension", "ext": "File extension, e.g. .txt",
}
for _name, _doc in _DOCS.items():
    if not FILTERS[_name].doc:
        FILTERS[_name].doc = _doc


def names() -> List[str]:
    return sorted(FILTERS)


def catalogue() -> List[Filter]:
    seen, out = set(), []
    for f in FILTERS.values():
        if id(f) not in seen:
            seen.add(id(f))
            out.append(f)
    return sorted(out, key=lambda f: f.name)


def aliases_of(f: Filter) -> Sequence[str]:
    return [k for k, v in FILTERS.items() if v is f and k != f.name]
