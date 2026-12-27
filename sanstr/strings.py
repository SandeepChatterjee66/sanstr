"""Classical string algorithms: exact matching, edit distance, LCS / diff.

Exact single-pattern matching
-----------------------------
``kmp_*``       Knuth–Morris–Pratt.  The prefix function π turns the pattern
                into a DFA with m+1 states; scanning is Θ(n) worst case and
                strictly *online* (one character at a time, O(m) state), so it
                streams over unbounded input without buffering.
``horspool_*``  Boyer–Moore–Horspool.  Skips up to m characters per probe
                using a bad-character table: O(n/m) on typical text, O(nm)
                worst case.
``str.find``    CPython's built-in "fastsearch": Crochemore–Perrin Two-Way
                for long needles (Θ(n) worst case, O(1) extra space) and a
                Horspool/Sunday hybrid with a bloom-filter skip otherwise.
                Implemented in C, it is the default hot path.

All three report identical results; tests check them against each other.

Approximate matching (dynamic programming)
------------------------------------------
``edit_distance``  Optimal-string-alignment (Damerau–Levenshtein with
                   adjacent transpositions), computed inside a diagonal band
                   of width 2k+1 (Ukkonen's cut-off): O(k·min(n, m)) time to
                   decide "distance ≤ k".  Powers "did you mean …?" hints.

Longest common subsequence / diff
---------------------------------
``diff``           Myers' O((N+M)·D) greedy shortest-edit-script algorithm on
                   the edit graph.  Its matched diagonals are an LCS of the two
                   sequences.  Common prefixes and suffixes are trimmed first,
                   so the typical one-line edit costs O(N).
``lcs``            The LCS itself, read off the edit script.
``unified_diff``   Hunks in the familiar ``diff -u`` format.
"""

from __future__ import annotations

from typing import Callable, Dict, Hashable, Iterable, Iterator, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Knuth–Morris–Pratt
# ---------------------------------------------------------------------------


def prefix_function(pattern: Sequence) -> List[int]:
    """π[i] = length of the longest proper border of pattern[:i+1]."""
    pi = [0] * len(pattern)
    k = 0
    for i in range(1, len(pattern)):
        while k and pattern[i] != pattern[k]:
            k = pi[k - 1]
        if pattern[i] == pattern[k]:
            k += 1
        pi[i] = k
    return pi


def kmp_find_all(text: str, pattern: str, overlapping: bool = False) -> List[int]:
    """Start offsets of ``pattern`` in ``text``."""
    if not pattern:
        raise ValueError("empty pattern")
    m = KMPMatcher(pattern, overlapping=overlapping)
    return list(m.feed(text))


class KMPMatcher:
    """Online KMP automaton.  ``feed`` may be called with successive chunks;
    match offsets are absolute positions in the concatenated stream."""

    __slots__ = ("pattern", "pi", "state", "pos", "overlapping")

    def __init__(self, pattern: str, overlapping: bool = False) -> None:
        self.pattern = pattern
        self.pi = prefix_function(pattern)
        self.state = 0
        self.pos = 0
        self.overlapping = overlapping

    def feed(self, chunk: str) -> Iterator[int]:
        p, pi, k, m = self.pattern, self.pi, self.state, len(self.pattern)
        base = self.pos
        for i, ch in enumerate(chunk):
            while k and ch != p[k]:
                k = pi[k - 1]
            if ch == p[k]:
                k += 1
            if k == m:
                yield base + i - m + 1
                k = pi[k - 1] if self.overlapping else 0
        self.state = k
        self.pos = base + len(chunk)


# ---------------------------------------------------------------------------
# Boyer–Moore–Horspool
# ---------------------------------------------------------------------------


def horspool_find_all(text: str, pattern: str) -> List[int]:
    """Non-overlapping start offsets, scanning left to right."""
    m, n = len(pattern), len(text)
    if not m:
        raise ValueError("empty pattern")
    shift: Dict[str, int] = {}
    for i, ch in enumerate(pattern[:-1]):
        shift[ch] = m - 1 - i
    last = pattern[-1]
    out = []
    i = 0
    while i <= n - m:
        ch = text[i + m - 1]
        if ch == last and text[i : i + m - 1] == pattern[:-1]:
            out.append(i)
            i += m
        else:
            i += shift.get(ch, m)
    return out


def builtin_find_all(text: str, pattern: str) -> List[int]:
    """Non-overlapping offsets using CPython's C fastsearch (Two-Way/Horspool)."""
    out = []
    i = text.find(pattern)
    m = len(pattern)
    while i >= 0:
        out.append(i)
        i = text.find(pattern, i + m)
    return out


SINGLE_PATTERN_ENGINES: Dict[str, Callable[[str, str], List[int]]] = {
    "builtin": builtin_find_all,
    "kmp": kmp_find_all,
    "horspool": horspool_find_all,
}

# ---------------------------------------------------------------------------
# Edit distance (banded DP) and suggestions
# ---------------------------------------------------------------------------


def edit_distance(a: str, b: str, limit: Optional[int] = None) -> int:
    """Optimal string alignment distance; returns ``limit + 1`` once exceeded."""
    if a == b:
        return 0
    n, m = len(a), len(b)
    k = max(n, m) if limit is None else limit
    if abs(n - m) > k:
        return k + 1
    big = k + 1
    prev2: List[int] = []
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [big] * (m + 1)
        cur[0] = i
        lo, hi = max(1, i - k), min(m, i + k)
        ai = a[i - 1]
        row_min = cur[0] if lo == 1 else big
        for j in range(lo, hi + 1):
            cost = 0 if ai == b[j - 1] else 1
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and ai == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, prev2[j - 2] + 1)
            cur[j] = v
            if v < row_min:
                row_min = v
        if row_min > k:
            return k + 1
        prev2, prev = prev, cur
    return min(prev[m], k + 1)


def suggest(word: str, candidates: Iterable[str], n: int = 3) -> List[str]:
    """Closest candidates within a length-scaled distance budget."""
    limit = max(1, len(word) // 3)
    scored = []
    for c in set(candidates):
        d = edit_distance(word.lower(), c.lower(), limit)
        if d <= limit:
            scored.append((d, c))
    return [c for _, c in sorted(scored)[:n]]


def did_you_mean(word: str, candidates: Iterable[str]) -> Optional[str]:
    s = suggest(word, candidates)
    if not s:
        return None
    return "did you mean " + " or ".join(repr(x) for x in s) + "?"


# ---------------------------------------------------------------------------
# Myers diff / LCS
# ---------------------------------------------------------------------------

Op = Tuple[str, int, int]  # ('=', i, j) keep a[i]==b[j]; ('-', i, -1) delete; ('+', -1, j) insert


def diff(a: Sequence[Hashable], b: Sequence[Hashable]) -> List[Op]:
    """Shortest edit script from ``a`` to ``b`` (Myers 1986)."""
    n, m = len(a), len(b)
    pre = 0
    while pre < n and pre < m and a[pre] == b[pre]:
        pre += 1
    suf = 0
    while suf < n - pre and suf < m - pre and a[n - 1 - suf] == b[m - 1 - suf]:
        suf += 1
    A, B = a[pre : n - suf], b[pre : m - suf]
    ops: List[Op] = [("=", i, i) for i in range(pre)]
    ops += [(op, i + pre if i >= 0 else -1, j + pre if j >= 0 else -1) for op, i, j in _myers(A, B)]
    ops += [("=", n - suf + t, m - suf + t) for t in range(suf)]
    return ops


def _myers(a: Sequence[Hashable], b: Sequence[Hashable]) -> List[Op]:
    n, m = len(a), len(b)
    if not n:
        return [("+", -1, j) for j in range(m)]
    if not m:
        return [("-", i, -1) for i in range(n)]
    maxd = n + m
    off = maxd + 1
    v = [0] * (2 * maxd + 3)
    trace: List[List[int]] = []
    for d in range(maxd + 1):
        trace.append(v[off - d - 1 : off + d + 2])
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and v[off + k - 1] < v[off + k + 1]):
                x = v[off + k + 1]  # step down: insertion
            else:
                x = v[off + k - 1] + 1  # step right: deletion
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            v[off + k] = x
            if x >= n and y >= m:
                return _backtrack(trace, a, b, d)
    raise AssertionError("unreachable")


def _backtrack(trace: List[List[int]], a, b, dmax: int) -> List[Op]:
    x, y = len(a), len(b)
    ops: List[Op] = []
    for d in range(dmax, 0, -1):
        vd = trace[d]  # covers k in [-d-1, d+1] at index k + d + 1
        def V(k: int) -> int:
            return vd[k + d + 1]
        k = x - y
        if k == -d or (k != d and V(k - 1) < V(k + 1)):
            pk = k + 1
        else:
            pk = k - 1
        px = V(pk)
        py = px - pk
        while x > px and y > py:
            x -= 1
            y -= 1
            ops.append(("=", x, y))
        if pk == k + 1:
            y -= 1
            ops.append(("+", -1, y))
        else:
            x -= 1
            ops.append(("-", x, -1))
    while x > 0 and y > 0:
        x -= 1
        y -= 1
        ops.append(("=", x, y))
    ops.reverse()
    return ops


def lcs(a: Sequence[Hashable], b: Sequence[Hashable]) -> List[Hashable]:
    """A longest common subsequence of ``a`` and ``b``."""
    return [a[i] for op, i, _ in diff(a, b) if op == "="]


def edit_stats(ops: Sequence[Op]) -> Tuple[int, int]:
    """(insertions, deletions)."""
    return sum(1 for o in ops if o[0] == "+"), sum(1 for o in ops if o[0] == "-")


def unified_diff(
    a_lines: Sequence[str], b_lines: Sequence[str], a_name: str = "a", b_name: str = "b", context: int = 3
) -> Iterator[str]:
    """``diff -u`` output; lines are expected to keep their line endings."""
    ops = diff(a_lines, b_lines)
    if all(o[0] == "=" for o in ops):
        return
    yield f"--- {a_name}\n"
    yield f"+++ {b_name}\n"
    changes = [i for i, o in enumerate(ops) if o[0] != "="]
    # Group changes whose context windows touch.
    groups: List[Tuple[int, int]] = []
    for idx in changes:
        lo, hi = max(0, idx - context), min(len(ops), idx + context + 1)
        if groups and lo <= groups[-1][1]:
            groups[-1] = (groups[-1][0], hi)
        else:
            groups.append((lo, hi))
    for lo, hi in groups:
        chunk = ops[lo:hi]
        a_start = next((i for op, i, _ in chunk if i >= 0), None)
        b_start = next((j for op, _, j in chunk if j >= 0), None)
        a_len = sum(1 for op, _, _ in chunk if op != "+")
        b_len = sum(1 for op, _, _ in chunk if op != "-")
        a_s = (a_start + 1) if a_start is not None else _anchor(ops, lo, 1)
        b_s = (b_start + 1) if b_start is not None else _anchor(ops, lo, 2)
        yield f"@@ -{a_s},{a_len} +{b_s},{b_len} @@\n"
        for op, i, j in chunk:
            line = a_lines[i] if op != "+" else b_lines[j]
            prefix = " " if op == "=" else op
            yield prefix + line if line.endswith("\n") else prefix + line + "\n\\ No newline at end of file\n"


def _anchor(ops: Sequence[Op], lo: int, which: int) -> int:
    for t in range(lo - 1, -1, -1):
        v = ops[t][which]
        if v >= 0:
            return v + 1
    return 0
