"""Word segmentation and case conversion as a finite-state transducer.

Identifier styles (``camelCase``, ``snake_case``, ``HTTPServer``…) are all
spellings of one underlying word list.  We recover that list with a Mealy
machine over four character classes::

    U = uppercase letter   L = lowercase letter or digit   S = separator   O = other

    state \\ input   U                L                 S
    ----------------------------------------------------------------
    START          → UPPER  (open)  → LOWER  (open)    → START
    LOWER          → UPPER  (cut)   → LOWER            → START (cut)
    UPPER          → ACRO           → LOWER            → START (cut)
    ACRO           → ACRO           → LOWER (cut before previous U)
                                                        → START (cut)

The one non-obvious transition, ACRO --L--> LOWER, splits ``HTTPServer`` as
``HTTP | Server``: when an uppercase run is followed by a lowercase letter,
the last uppercase letter starts the next word.  The machine needs one
character of delay, i.e. it is a sequential transducer with lookahead 1.
Character classes come from ``str.isupper``/``str.islower``, so it is
Unicode-aware (``ÉcoleNormale`` → ``école_normale``).
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import List, Tuple

_START, _LOWER, _UPPER, _ACRO = range(4)


@lru_cache(maxsize=4096)
def words(text: str) -> Tuple[str, ...]:
    out: List[str] = []
    cur: List[str] = []
    state = _START
    for ch in text:
        if ch.isupper():
            if state == _LOWER:
                out.append("".join(cur))
                cur = []
                state = _UPPER
            elif state in (_UPPER, _ACRO):
                state = _ACRO
            else:
                state = _UPPER
            cur.append(ch)
        elif ch.isalnum():
            if state == _ACRO:
                # HTTPServer: the last capital belongs to the next word.
                last = cur.pop()
                out.append("".join(cur))
                cur = [last]
            cur.append(ch)
            state = _LOWER
        else:  # separator: space, '_', '-', '.', punctuation …
            if cur:
                out.append("".join(cur))
                cur = []
            state = _START
    if cur:
        out.append("".join(cur))
    return tuple(out)


def _cap(w: str) -> str:
    return w[:1].upper() + w[1:].lower()


def camel(text: str) -> str:
    ws = words(text)
    return ws[0].lower() + "".join(_cap(w) for w in ws[1:]) if ws else ""


def pascal(text: str) -> str:
    return "".join(_cap(w) for w in words(text))


def snake(text: str) -> str:
    return "_".join(w.lower() for w in words(text))


def kebab(text: str) -> str:
    return "-".join(w.lower() for w in words(text))


def constant(text: str) -> str:
    return "_".join(w.upper() for w in words(text))


_WORD = re.compile(r"\S+")


def title(text: str) -> str:
    """Capitalise each whitespace-separated word (``they're`` stays ``They're``)."""
    return _WORD.sub(lambda m: _cap(m.group(0)), text)


def sentence(text: str) -> str:
    s = text.strip()
    return s[:1].upper() + s[1:].lower()


_SLUG_DROP = re.compile(r"[^a-z0-9]+")


def slug(text: str) -> str:
    """ASCII, lowercase, hyphen-separated; safe for file names and URLs."""
    ascii_ = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return _SLUG_DROP.sub("-", ascii_.lower()).strip("-")


def swapcase_words(text: str) -> str:
    return text.swapcase()


def preserve_case(source: str, replacement: str) -> str:
    """Re-case ``replacement`` to follow the casing pattern of ``source``.

    ``foo→bar``: ``Foo→Bar``, ``FOO→BAR``, ``foo→bar``; mixed sources fall back
    to a character-by-character copy of the case mask.
    """
    if not source or not any(c.isalpha() for c in source):
        return replacement
    letters = [c for c in source if c.isalpha()]
    if all(c.isupper() for c in letters):
        return replacement.upper()
    if all(c.islower() for c in letters):
        return replacement.lower()
    if letters[0].isupper() and all(c.islower() for c in letters[1:]):
        return replacement[:1].upper() + replacement[1:].lower()
    out = []
    for i, ch in enumerate(replacement):
        ref = source[min(i, len(source) - 1)]
        out.append(ch.upper() if ref.isupper() else ch.lower())
    return "".join(out)
