"""Finite automata: Thompson NFAs, subset construction, Hopcroft minimisation.

This module is the "textbook" core of sanstr.  It is used to *analyse*
patterns (``sanstr explain``, glob overlap checks, tests), while hot paths
execute on Python's C-implemented ``re`` engine.  The two are kept honest by
differential tests that check they accept exactly the same strings.

Pipeline::

    regex AST --Thompson--> ε-NFA --subset construction--> DFA --Hopcroft--> minimal DFA

All automata run over an :class:`~sanstr.automata.charset.Alphabet` of
character classes rather than raw code points.
"""

from __future__ import annotations

from collections import deque
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

from ..errors import PatternError
from .charset import Alphabet, CharSet

# ---------------------------------------------------------------------------
# Regular-expression AST (the algebra the theory is stated in)
# ---------------------------------------------------------------------------


class Node:
    __slots__ = ()


class Eps(Node):
    """The empty string ε."""

    __slots__ = ()


class Sym(Node):
    """One character drawn from a set."""

    __slots__ = ("cs",)

    def __init__(self, cs: CharSet) -> None:
        self.cs = cs


class Cat(Node):
    __slots__ = ("parts",)

    def __init__(self, parts: Sequence[Node]) -> None:
        self.parts = list(parts)


class Alt(Node):
    __slots__ = ("options",)

    def __init__(self, options: Sequence[Node]) -> None:
        self.options = list(options)


class Star(Node):
    __slots__ = ("inner",)

    def __init__(self, inner: Node) -> None:
        self.inner = inner


def lit(s: str) -> Node:
    return Cat([Sym(CharSet.of(c)) for c in s]) if s else Eps()


# ---------------------------------------------------------------------------
# NFA
# ---------------------------------------------------------------------------


class NFA:
    """ε-NFA with a single start and a single accepting state (Thompson form)."""

    def __init__(self) -> None:
        self.eps: List[List[int]] = []
        self.edges: List[List[Tuple[CharSet, int]]] = []
        self.start = 0
        self.accept = 0

    def new_state(self) -> int:
        self.eps.append([])
        self.edges.append([])
        return len(self.eps) - 1

    @property
    def size(self) -> int:
        return len(self.eps)

    @classmethod
    def from_ast(cls, node: Node) -> "NFA":
        nfa = cls()
        nfa.start, nfa.accept = nfa._build(node)
        return nfa

    def _build(self, node: Node) -> Tuple[int, int]:
        # Iterative-friendly recursion depth is bounded by AST depth, which for
        # globs is at most the brace-nesting depth.
        if isinstance(node, Eps):
            s = self.new_state()
            return s, s
        if isinstance(node, Sym):
            s, t = self.new_state(), self.new_state()
            self.edges[s].append((node.cs, t))
            return s, t
        if isinstance(node, Cat):
            if not node.parts:
                s = self.new_state()
                return s, s
            first_s, prev_t = self._build(node.parts[0])
            for part in node.parts[1:]:
                s, t = self._build(part)
                self.eps[prev_t].append(s)
                prev_t = t
            return first_s, prev_t
        if isinstance(node, Alt):
            s, t = self.new_state(), self.new_state()
            for opt in node.options:
                os_, ot = self._build(opt)
                self.eps[s].append(os_)
                self.eps[ot].append(t)
            return s, t
        if isinstance(node, Star):
            s, t = self.new_state(), self.new_state()
            is_, it = self._build(node.inner)
            self.eps[s] += [is_, t]
            self.eps[it] += [is_, t]
            return s, t
        raise TypeError(f"unknown regex node {node!r}")

    def charsets(self) -> List[CharSet]:
        return [cs for row in self.edges for cs, _ in row]

    def closure(self, states: Iterable[int]) -> FrozenSet[int]:
        seen: Set[int] = set(states)
        stack = list(seen)
        while stack:
            for t in self.eps[stack.pop()]:
                if t not in seen:
                    seen.add(t)
                    stack.append(t)
        return frozenset(seen)

    def accepts(self, text: str) -> bool:
        """Direct NFA simulation (Thompson's algorithm): O(|text| * |states|)."""
        current = self.closure([self.start])
        for ch in text:
            cp = ord(ch)
            nxt = [t for s in current for cs, t in self.edges[s] if cp in cs]
            if not nxt:
                return False
            current = self.closure(nxt)
        return self.accept in current


# ---------------------------------------------------------------------------
# DFA
# ---------------------------------------------------------------------------

DEFAULT_STATE_LIMIT = 20_000


class DFA:
    """A complete DFA over an alphabet of character classes."""

    def __init__(self, alphabet: Alphabet, trans: List[List[int]], accepting: List[bool], start: int = 0):
        self.alphabet = alphabet
        self.trans = trans
        self.accepting = accepting
        self.start = start

    def __len__(self) -> int:
        return len(self.trans)

    # -- construction -------------------------------------------------------
    @classmethod
    def from_nfa(cls, nfa: NFA, alphabet: Optional[Alphabet] = None, limit: int = DEFAULT_STATE_LIMIT) -> "DFA":
        """Rabin–Scott subset construction.

        Worst case is exponential in the NFA size (the language
        ``(a|b)*a(a|b)^n`` needs 2^n DFA states), so a state budget guards it.
        """
        alpha = alphabet or Alphabet(nfa.charsets())
        cls_of_edge: Dict[CharSet, List[int]] = {}
        for cs in nfa.charsets():
            if cs not in cls_of_edge:
                cls_of_edge[cs] = alpha.classes_in(cs)
        k = len(alpha)
        start = nfa.closure([nfa.start])
        ids: Dict[FrozenSet[int], int] = {start: 0}
        order = [start]
        trans: List[List[int]] = []
        queue = deque([start])
        while queue:
            S = queue.popleft()
            moves: Dict[int, Set[int]] = {}
            for s in S:
                for cs, t in nfa.edges[s]:
                    for c in cls_of_edge[cs]:
                        moves.setdefault(c, set()).add(t)
            row = []
            for c in range(k):
                T = nfa.closure(moves[c]) if c in moves else frozenset()
                tid = ids.get(T)
                if tid is None:
                    tid = ids[T] = len(order)
                    order.append(T)
                    queue.append(T)
                    if len(order) > limit:
                        raise PatternError(
                            f"pattern needs more than {limit} DFA states",
                            hint="this is the exponential worst case of the subset construction; simplify the pattern",
                        )
                row.append(tid)
            trans.append(row)
        accepting = [nfa.accept in S for S in order]
        return cls(alpha, trans, accepting, 0)

    @classmethod
    def from_ast(cls, node: Node) -> "DFA":
        return cls.from_nfa(NFA.from_ast(node)).minimize()

    # -- execution ----------------------------------------------------------
    def accepts(self, text: str) -> bool:
        state = self.start
        trans, classify = self.trans, self.alphabet.classify
        for ch in text:
            state = trans[state][classify(ord(ch))]
        return self.accepting[state]

    # -- analysis -----------------------------------------------------------
    def dead_states(self) -> Set[int]:
        """States from which no accepting state is reachable."""
        n = len(self.trans)
        rev: List[List[int]] = [[] for _ in range(n)]
        for p, row in enumerate(self.trans):
            for q in row:
                rev[q].append(p)
        live = {q for q in range(n) if self.accepting[q]}
        stack = list(live)
        while stack:
            for p in rev[stack.pop()]:
                if p not in live:
                    live.add(p)
                    stack.append(p)
        return set(range(n)) - live

    def is_empty(self) -> bool:
        return self.start in self.dead_states()

    def minimize(self) -> "DFA":
        """Hopcroft's algorithm, O(k · n log n), then canonical BFS numbering."""
        n, k = len(self.trans), len(self.alphabet)
        inv: List[List[List[int]]] = [[[] for _ in range(n)] for _ in range(k)]
        for p, row in enumerate(self.trans):
            for c, q in enumerate(row):
                inv[c][q].append(p)
        acc = [p for p in range(n) if self.accepting[p]]
        rej = [p for p in range(n) if not self.accepting[p]]
        blocks: List[Set[int]] = [set(b) for b in (acc, rej) if b]
        block_of = [0] * n
        for b, members in enumerate(blocks):
            for p in members:
                block_of[p] = b
        work: Set[int] = set()
        if len(blocks) == 2:
            work.add(0 if len(blocks[0]) <= len(blocks[1]) else 1)
        while work:
            splitter = list(blocks[work.pop()])
            for c in range(k):
                inv_c = inv[c]
                X: Set[int] = set()
                for q in splitter:
                    X.update(inv_c[q])
                if not X:
                    continue
                touched: Dict[int, Set[int]] = {}
                for p in X:
                    touched.setdefault(block_of[p], set()).add(p)
                for b, inter in touched.items():
                    Y = blocks[b]
                    if len(inter) == len(Y):
                        continue
                    diff = Y - inter
                    blocks[b] = inter
                    nb = len(blocks)
                    blocks.append(diff)
                    for p in diff:
                        block_of[p] = nb
                    if b in work:
                        work.add(nb)
                    else:
                        work.add(b if len(inter) <= len(diff) else nb)
        # Rebuild, numbering blocks in BFS order from the start state.
        start_b = block_of[self.start]
        order = [start_b]
        index = {start_b: 0}
        trans: List[List[int]] = []
        i = 0
        while i < len(order):
            rep = next(iter(blocks[order[i]]))
            row = []
            for q in self.trans[rep]:
                b = block_of[q]
                if b not in index:
                    index[b] = len(order)
                    order.append(b)
                row.append(index[b])
            trans.append(row)
            i += 1
        accepting = [self.accepting[next(iter(blocks[b]))] for b in order]
        return DFA(self.alphabet, trans, accepting, 0)

    def edges(self, state: int) -> List[Tuple[CharSet, int]]:
        """Outgoing edges of ``state`` with classes to the same target merged."""
        by_target: Dict[int, CharSet] = {}
        for c, q in enumerate(self.trans[state]):
            cs = self.alphabet.classes[c]
            by_target[q] = by_target[q] | cs if q in by_target else cs
        return sorted(((cs, q) for q, cs in by_target.items()), key=lambda e: e[1])

    def table(self) -> str:
        """Plain-text transition table; the dead state is omitted."""
        dead = self.dead_states()
        lines = []
        for p in range(len(self.trans)):
            if p in dead:
                continue
            mark = ("→" if p == self.start else " ") + ("*" if self.accepting[p] else " ")
            arrows = [f"{cs.describe()} → q{q}" for cs, q in self.edges(p) if q not in dead]
            lines.append(f"{mark} q{p}: " + ("; ".join(arrows) if arrows else "(no exits)"))
        if dead:
            lines.append("  (all other transitions go to a dead state)")
        return "\n".join(lines)

    def to_dot(self, name: str = "dfa") -> str:
        dead = self.dead_states()
        out = [f'digraph "{name}" {{', "  rankdir=LR;", '  node [shape=circle, fontname="monospace"];',
               '  edge [fontname="monospace"];', '  __start [shape=point, label=""];',
               f"  __start -> q{self.start};"]
        for p in range(len(self.trans)):
            if p in dead:
                continue
            shape = "doublecircle" if self.accepting[p] else "circle"
            out.append(f"  q{p} [shape={shape}];")
            for cs, q in self.edges(p):
                if q not in dead:
                    label = cs.describe().replace("\\", "\\\\").replace('"', '\\"')
                    out.append(f'  q{p} -> q{q} [label="{label}"];')
        out.append("}")
        return "\n".join(out)


# ---------------------------------------------------------------------------
# Products: intersection, difference, equivalence — with shortest witnesses
# ---------------------------------------------------------------------------


def joint_dfas(asts: Sequence[Node]) -> List[DFA]:
    """Minimal DFAs for several ASTs over one shared alphabet."""
    nfas = [NFA.from_ast(a) for a in asts]
    alpha = Alphabet(cs for n in nfas for cs in n.charsets())
    return [DFA.from_nfa(n, alpha).minimize() for n in nfas]


def shortest_witness(a: DFA, b: DFA, want: Callable[[bool, bool], bool]) -> Optional[str]:
    """BFS over the product automaton A×B.

    Returns the shortest string w with ``want(a accepts w, b accepts w)``, or
    None if no such string exists.  Both DFAs must share an alphabet.
    """
    start = (a.start, b.start)
    parent: Dict[Tuple[int, int], Tuple[Optional[Tuple[int, int]], int]] = {start: (None, -1)}
    queue = deque([start])
    while queue:
        pa, pb = pair = queue.popleft()
        if want(a.accepting[pa], b.accepting[pb]):
            chars = []
            node: Optional[Tuple[int, int]] = pair
            while node is not None:
                prev, c = parent[node]
                if c >= 0:
                    chars.append(a.alphabet.classes[c].sample())
                node = prev
            return "".join(reversed(chars))
        for c in range(len(a.alphabet)):
            nxt = (a.trans[pa][c], b.trans[pb][c])
            if nxt not in parent:
                parent[nxt] = (pair, c)
                queue.append(nxt)
    return None


def compare(x: Node, y: Node) -> Dict[str, Optional[str]]:
    """Language relationship between two patterns, with example strings."""
    a, b = joint_dfas([x, y])
    return {
        "both": shortest_witness(a, b, lambda p, q: p and q),
        "only_first": shortest_witness(a, b, lambda p, q: p and not q),
        "only_second": shortest_witness(a, b, lambda p, q: q and not p),
    }
