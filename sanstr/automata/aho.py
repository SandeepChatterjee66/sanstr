"""Multi-pattern literal matching: Aho–Corasick and trie-compiled regexes.

Problem (as an automaton): given a finite set of words P = {p1..pk}, find
their occurrences in a text.  The language Σ*·(p1|…|pk) is regular, and the
Aho–Corasick automaton is its DFA built directly from the trie of P:

* goto   — trie edges,
* fail   — longest proper suffix of the current state that is also a trie node
           (the Knuth–Morris–Pratt failure function generalised to a trie),
* output — patterns that end at the current state (via dictionary links).

Scanning is O(n + z) for a text of length n with z matches, independent of k.

Two engines live here:

``AhoCorasick``
    A pure-Python *lazy DFA*: goto+fail transitions are folded into a direct
    transition table on first use and memoised (the RE2 technique), so each
    input character costs a single dict lookup.  Used for streaming, for
    ``--engine aho`` and as the reference oracle in differential tests.

``trie_regex``
    Compiles the same trie into a Python regular expression whose
    alternatives are factored by common prefix.  It runs inside the C ``re``
    engine and is the fast default for replacements.

Both implement *leftmost-longest, non-overlapping* semantics (POSIX), so they
can be swapped freely and are tested against each other.
"""

from __future__ import annotations

import re
from typing import Dict, Iterator, List, Sequence, Tuple

Match = Tuple[int, int, int]  # (start, end, pattern index)


class AhoCorasick:
    def __init__(self, patterns: Sequence[str]) -> None:
        if not patterns or any(p == "" for p in patterns):
            raise ValueError("patterns must be non-empty strings")
        self.patterns = list(patterns)
        self.maxlen = max(len(p) for p in patterns)
        goto: List[Dict[str, int]] = [{}]
        term: List[int] = [-1]  # pattern index ending exactly here (longest wins: same node)
        for idx, p in enumerate(patterns):
            s = 0
            for ch in p:
                nxt = goto[s].get(ch)
                if nxt is None:
                    nxt = len(goto)
                    goto[s][ch] = nxt
                    goto.append({})
                    term.append(-1)
                s = nxt
            if term[s] < 0:
                term[s] = idx
        # BFS for failure and dictionary-suffix links.
        fail = [0] * len(goto)
        dict_link = [-1] * len(goto)
        order: List[int] = []
        queue = list(goto[0].values())
        for s in queue:
            fail[s] = 0
        head = 0
        while head < len(queue):
            s = queue[head]
            head += 1
            order.append(s)
            for ch, t in goto[s].items():
                f = fail[s]
                while f and ch not in goto[f]:
                    f = fail[f]
                fail[t] = goto[f].get(ch, 0) if goto[f].get(ch, 0) != t else 0
                dict_link[t] = fail[t] if term[fail[t]] >= 0 else dict_link[fail[t]]
                queue.append(t)
        self._goto = goto
        self._fail = fail
        self._term = term
        self._dict = dict_link
        self._depth = self._depths()
        # Lazy DFA table: starts as the trie, filled in on demand.
        self._delta: List[Dict[str, int]] = [dict(g) for g in goto]

    def _depths(self) -> List[int]:
        depth = [0] * len(self._goto)
        stack = [0]
        while stack:
            s = stack.pop()
            for t in self._goto[s].values():
                depth[t] = depth[s] + 1
                stack.append(t)
        return depth

    @property
    def states(self) -> int:
        return len(self._goto)

    def _step(self, s: int, ch: str) -> int:
        """Resolve δ(s, ch) through failure links and memoise it."""
        f = s
        while True:
            t = self._goto[f].get(ch)
            if t is not None:
                break
            if f == 0:
                t = 0
                break
            f = self._fail[f]
        self._delta[s][ch] = t
        return t

    def iter_all(self, text: str) -> Iterator[Tuple[int, int]]:
        """All (end_exclusive, pattern_index) occurrences, overlapping allowed."""
        delta, step, term, dlink = self._delta, self._step, self._term, self._dict
        s = 0
        for i, ch in enumerate(text):
            t = delta[s].get(ch)
            s = t if t is not None else step(s, ch)
            o = s if term[s] >= 0 else dlink[s]
            while o > 0:
                yield i + 1, term[o]
                o = dlink[o]

    def finditer(self, text: str) -> Iterator[Match]:
        """Leftmost-longest non-overlapping matches."""
        best: Dict[int, Tuple[int, int]] = {}
        pats = self.patterns
        for end, idx in self.iter_all(text):
            start = end - len(pats[idx])
            cur = best.get(start)
            if cur is None or end > cur[0]:
                best[start] = (end, idx)
        pos = 0
        for start in sorted(best):
            if start >= pos:
                end, idx = best[start]
                yield start, end, idx
                pos = end

    def replace(self, text: str, replacements: Sequence[str]) -> Tuple[str, int]:
        out: List[str] = []
        pos = n = 0
        for start, end, idx in self.finditer(text):
            out.append(text[pos:start])
            out.append(replacements[idx])
            pos = end
            n += 1
        out.append(text[pos:])
        return "".join(out), n

    def describe(self) -> str:
        """The automaton in human-readable form (for ``sanstr explain``)."""
        lines = [f"{self.states} states, {len(self.patterns)} patterns, max length {self.maxlen}"]
        # Reconstruct the string spelled by each state.
        label = [""] * len(self._goto)
        stack = [0]
        while stack:
            s = stack.pop()
            for ch, t in self._goto[s].items():
                label[t] = label[s] + ch
                stack.append(t)
        for s in sorted(range(len(self._goto)), key=lambda q: (self._depth[q], label[q])):
            edges = ", ".join(f"{ch!r}→{t}" for ch, t in sorted(self._goto[s].items()))
            out = self.patterns[self._term[s]] if self._term[s] >= 0 else ""
            lines.append(
                f"  {s:>3} {label[s] or 'ε'!r:<14} goto[{edges}] fail→{self._fail[s]}"
                + (f"  emits {out!r}" if out else "")
            )
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Trie → regex
# ---------------------------------------------------------------------------

_MAX_TRIE_NESTING = 150  # sre's compiler recurses per group; stay well clear


def trie_regex(words: Sequence[str]) -> str:
    """A regex for the word set, factored by common prefixes.

    At every trie node the alternatives start with distinct characters, so
    the backtracking engine tries at most one branch per character and
    behaves like a DFA walk.  Children are emitted before the "stop here"
    option (a greedy ``?``), which yields leftmost-*longest* matches.
    Falls back to a length-sorted flat alternation for pathological tries.
    """
    trie: Dict[str, dict] = {}
    for w in words:
        node = trie
        for ch in w:
            node = node.setdefault(ch, {})
        node[""] = {}

    depth = _branch_depth(trie)
    if depth > _MAX_TRIE_NESTING:
        return "|".join(re.escape(w) for w in sorted(set(words), key=len, reverse=True))
    return _emit(trie)


def _branch_depth(trie: dict) -> int:
    best = 0
    stack = [(trie, 0)]
    while stack:
        node, d = stack.pop()
        nd = d + (1 if len(node) > 1 else 0)
        best = max(best, nd)
        for k, child in node.items():
            if k:
                stack.append((child, nd))
    return best


def _emit(node: dict) -> str:
    terminal = "" in node
    keys = sorted(k for k in node if k)
    if not keys:
        return ""
    # Collapse single-child chains into a literal run.
    if len(keys) == 1 and not terminal:
        run = [keys[0]]
        child = node[keys[0]]
        while len(child) == 1 and "" not in child:
            (k,) = child.keys()
            run.append(k)
            child = child[k]
        body = re.escape("".join(run)) + _emit(child)
        return body
    leaves = [k for k in keys if list(node[k].keys()) == [""]]
    branches = [k for k in keys if k not in leaves]
    alts = [re.escape(k) + _emit(node[k]) for k in branches]
    if leaves:
        if len(leaves) == 1:
            alts.append(re.escape(leaves[0]))
        else:
            alts.append("[" + "".join(_class_escape(k) for k in leaves) + "]")
    # A single alternative never has a top-level '|', so it needs no group.
    if terminal:
        return "(?:" + "|".join(alts) + ")?"
    return alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"


def _class_escape(ch: str) -> str:
    return "\\" + ch if ch in "\\]^-[" else ch
