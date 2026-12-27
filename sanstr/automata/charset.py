"""Character sets as sorted interval lists, and alphabet compression.

Unicode has 1,114,112 code points, so automata never label edges with single
characters.  Edges carry :class:`CharSet` values (unions of closed intervals)
and, before determinisation, the alphabet is *compressed* into equivalence
classes ("minterms"): two characters belong to the same class iff every
CharSet in the automaton either contains both or neither.  A DFA over the
classes is then exactly as expressive as one over raw code points, but has a
handful of columns instead of a million.  This is the same trick RE2, Rust's
``regex`` and lexer generators such as flex use.
"""

from __future__ import annotations

from bisect import bisect_right
from typing import Iterable, List, Sequence, Tuple

MAX_CP = 0x10FFFF

Interval = Tuple[int, int]


class CharSet:
    """An immutable set of code points stored as disjoint, sorted intervals."""

    __slots__ = ("ranges",)

    def __init__(self, ranges: Iterable[Interval] = ()) -> None:
        self.ranges: Tuple[Interval, ...] = _normalize(ranges)

    # -- constructors -------------------------------------------------------
    @classmethod
    def of(cls, chars: str) -> "CharSet":
        return cls((ord(c), ord(c)) for c in chars)

    @classmethod
    def range(cls, lo: str, hi: str) -> "CharSet":
        return cls([(ord(lo), ord(hi))])

    @classmethod
    def any(cls) -> "CharSet":
        return cls([(0, MAX_CP)])

    # -- algebra ------------------------------------------------------------
    def __or__(self, other: "CharSet") -> "CharSet":
        return CharSet(self.ranges + other.ranges)

    def __invert__(self) -> "CharSet":
        out: List[Interval] = []
        prev = 0
        for lo, hi in self.ranges:
            if lo > prev:
                out.append((prev, lo - 1))
            prev = hi + 1
        if prev <= MAX_CP:
            out.append((prev, MAX_CP))
        return CharSet(out)

    def __sub__(self, other: "CharSet") -> "CharSet":
        return self & ~other

    def __and__(self, other: "CharSet") -> "CharSet":
        out: List[Interval] = []
        a, b = self.ranges, other.ranges
        i = j = 0
        while i < len(a) and j < len(b):
            lo = max(a[i][0], b[j][0])
            hi = min(a[i][1], b[j][1])
            if lo <= hi:
                out.append((lo, hi))
            if a[i][1] < b[j][1]:
                i += 1
            else:
                j += 1
        return CharSet(out)

    def __contains__(self, cp: int) -> bool:
        r = self.ranges
        k = bisect_right(r, (cp, MAX_CP + 1)) - 1
        return k >= 0 and r[k][0] <= cp <= r[k][1]

    def __bool__(self) -> bool:
        return bool(self.ranges)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, CharSet) and self.ranges == other.ranges

    def __hash__(self) -> int:
        return hash(self.ranges)

    def size(self) -> int:
        return sum(hi - lo + 1 for lo, hi in self.ranges)

    def sample(self) -> str:
        """A representative character, preferring printable ASCII."""
        for lo, hi in self.ranges:
            for cp in range(max(lo, 0x21), min(hi, 0x7E) + 1):
                if chr(cp).isalnum():
                    return chr(cp)
        for lo, hi in self.ranges:
            for cp in range(max(lo, 0x20), min(hi, 0x7E) + 1):
                return chr(cp)
        return chr(self.ranges[0][0])

    def describe(self) -> str:
        """Human-readable label, e.g. ``a``, ``[0-9a-f]`` or ``[^/]``."""
        if not self.ranges:
            return "∅"
        if self.ranges == ((0, MAX_CP),):
            return "Σ"
        comp = ~self
        if comp.size() < self.size() and len(comp.ranges) <= 4:
            return "[^" + _fmt_ranges(comp.ranges) + "]"
        if len(self.ranges) == 1 and self.ranges[0][0] == self.ranges[0][1]:
            return _fmt_cp(self.ranges[0][0])
        return "[" + _fmt_ranges(self.ranges) + "]"

    def __repr__(self) -> str:
        return f"CharSet({self.describe()})"


def _normalize(ranges: Iterable[Interval]) -> Tuple[Interval, ...]:
    rs = sorted((lo, hi) for lo, hi in ranges if lo <= hi)
    out: List[Interval] = []
    for lo, hi in rs:
        if out and lo <= out[-1][1] + 1:
            if hi > out[-1][1]:
                out[-1] = (out[-1][0], hi)
        else:
            out.append((lo, hi))
    return tuple(out)


def _fmt_cp(cp: int) -> str:
    c = chr(cp)
    if c in "\\]^-[":
        return "\\" + c
    if c.isprintable() and not c.isspace():
        return c
    return {9: "\\t", 10: "\\n", 13: "\\r", 32: "␠"}.get(cp, f"\\u{cp:04x}")


def _fmt_ranges(ranges: Sequence[Interval]) -> str:
    parts = []
    for lo, hi in ranges:
        if lo == hi:
            parts.append(_fmt_cp(lo))
        elif hi == lo + 1:
            parts.append(_fmt_cp(lo) + _fmt_cp(hi))
        else:
            parts.append(_fmt_cp(lo) + "-" + _fmt_cp(hi))
    return "".join(parts)


class Alphabet:
    """A partition of the code-point space into equivalence classes.

    Built from every CharSet an automaton uses.  ``classify(cp)`` maps a code
    point to its class id in O(log b) via binary search over the segment
    boundaries, where b is the number of distinct interval endpoints.
    """

    def __init__(self, sets: Iterable[CharSet]) -> None:
        sets = list(dict.fromkeys(sets))  # dedupe, keep order
        bounds = {0, MAX_CP + 1}
        for s in sets:
            for lo, hi in s.ranges:
                bounds.add(lo)
                bounds.add(hi + 1)
        self._starts: List[int] = sorted(bounds)[:-1]
        # Segment i covers [starts[i], starts[i+1]-1]; its signature is the
        # tuple of memberships.  Equal signatures => same class.
        sig_to_class = {}
        self._seg_class: List[int] = []
        members: List[List[Interval]] = []
        ends = self._starts[1:] + [MAX_CP + 1]
        for lo, nxt in zip(self._starts, ends):
            sig = tuple(lo in s for s in sets)
            cls = sig_to_class.get(sig)
            if cls is None:
                cls = sig_to_class[sig] = len(members)
                members.append([])
            members[cls].append((lo, nxt - 1))
            self._seg_class.append(cls)
        self.classes: List[CharSet] = [CharSet(m) for m in members]

    def __len__(self) -> int:
        return len(self.classes)

    def classify(self, cp: int) -> int:
        return self._seg_class[bisect_right(self._starts, cp) - 1]

    def classes_in(self, s: CharSet) -> List[int]:
        """Ids of the classes contained in ``s`` (s must be one of the inputs)."""
        return [i for i, c in enumerate(self.classes) if c.ranges[0][0] in s]
