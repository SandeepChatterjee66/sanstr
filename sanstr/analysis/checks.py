"""Static checks backed by SAT/SMT solving.

Unreachable branches (``sanstr check``)
---------------------------------------
For every IF/ELIF/ELSE chain we ask whether branch i can be taken::

    path ∧ ¬c₀ ∧ … ∧ ¬cᵢ₋₁ ∧ cᵢ      satisfiable?

With Z3 each reference ``$$x`` becomes a triple of unknowns — its text
S (String), whether it is numeric P (Bool) and its numeric value N (Real) —
and each comparison is encoded with the evaluator's exact rule, e.g.::

    $$age > 18   ⟼   (P ∧ N > 18) ∨ (¬P ∧ S > "18")     (lexicographic)

Everything the evaluator does that is not modelled (filters, list
membership, regex ``matches``) becomes an opaque Boolean keyed by its source
text.  The encoding therefore *over-approximates* the real behaviour: when
the solver says UNSAT the branch is truly dead; SAT proves nothing.  Without
Z3, the same check runs on the propositional skeleton with the built-in
DPLL solver (:mod:`sanstr.analysis.logic`) — weaker but still sound.

Path conditions are dropped on entering a new scope (blocks, FOR bodies)
and after SET, where variables may change meaning.

Rename injectivity (``sanstr explain rename``)
-----------------------------------------------
A rule ``pattern->target`` collides iff there are names x ≠ y in L(pattern)
with f(x) = f(y).  Captures become String unknowns constrained by regular-
membership atoms, names and targets become concatenations, and Z3's string
solver decides the query.  UNSAT is a proof of injectivity for *every*
possible directory; SAT yields two concrete colliding names, which are
re-checked against the real implementation before being reported.

Rule interactions (``sanstr explain rules``)
--------------------------------------------
Aho–Corasick over the replacement texts finds rules whose output contains
another rule's pattern — the cases where sanstr's simultaneous semantics
differ from applying the rules one by one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..automata.aho import AhoCorasick
from ..automata.charset import CharSet
from ..template import Template
from ..template.expr import Expr, to_source
from ..template.nodes import Block, For, If, Set
from ..template.values import to_number, to_text, truthy
from . import logic

try:  # optional dependency
    import z3  # type: ignore

    HAVE_Z3 = True
except Exception:  # pragma: no cover - depends on environment
    z3 = None
    HAVE_Z3 = False

Z3_TIMEOUT_MS = 5000
Z3_MAX_CHAR = 0x2FFFF


def solver_name() -> str:
    return f"z3 {z3.get_version_string()}" if HAVE_Z3 else "built-in DPLL (install z3-solver for string/arithmetic reasoning)"


# ---------------------------------------------------------------------------
# Condition encodings
# ---------------------------------------------------------------------------


class _SatBackend:
    """Propositional skeleton: every atom is an opaque variable."""

    name = "dpll"

    def atom(self, e: Expr):
        return ("var", to_source(e))

    def lit(self, b: bool):
        return logic.TRUE if b else logic.FALSE

    def Not(self, f):
        return logic.Not(f)

    def And(self, *fs):
        return logic.And(*fs)

    def Or(self, *fs):
        return logic.Or(*fs)

    def sat(self, fs) -> Optional[bool]:
        return logic.satisfiable(logic.And(*fs)) is not None

    def encode(self, e: Expr):
        k = e[0]
        if k == "lit":
            return self.lit(truthy(e[1]))
        if k == "not":
            return self.Not(self.encode(e[1]))
        if k == "and":
            return self.And(self.encode(e[1]), self.encode(e[2]))
        if k == "or":
            return self.Or(self.encode(e[1]), self.encode(e[2]))
        return self.atom(e)


class _Z3Backend(_SatBackend):
    name = "z3"

    def __init__(self) -> None:
        self._terms: Dict[str, Tuple[Any, Any, Any]] = {}
        self._opaque: Dict[str, Any] = {}

    def lit(self, b: bool):
        return z3.BoolVal(b)

    def Not(self, f):
        return z3.Not(f)

    def And(self, *fs):
        return z3.And(*fs) if fs else z3.BoolVal(True)

    def Or(self, *fs):
        return z3.Or(*fs) if fs else z3.BoolVal(False)

    def sat(self, fs) -> Optional[bool]:
        s = z3.Solver()
        s.set("timeout", Z3_TIMEOUT_MS)
        s.add(*fs)
        r = s.check()
        return None if r == z3.unknown else r == z3.sat

    def opaque(self, key: str):
        if key not in self._opaque:
            self._opaque[key] = z3.Bool(f"opaque[{key}]")
        return self._opaque[key]

    def term(self, e: Expr):
        """(S, P, N) for an operand."""
        if e[0] == "lit":
            v = e[1]
            n = to_number(v)
            return (z3.StringVal(to_text(v)), z3.BoolVal(n is not None), z3.RealVal(n if n is not None else 0))
        if e[0] == "var" and not e[1].segs and not e[1].arith and e[1].split is None:
            key = e[1].name
        else:
            key = to_source(e)
        if key not in self._terms:
            self._terms[key] = (z3.String(f"S[{key}]"), z3.Bool(f"P[{key}]"), z3.Real(f"N[{key}]"))
        return self._terms[key]

    def encode(self, e: Expr):
        k = e[0]
        if k == "lit":
            return z3.BoolVal(truthy(e[1]))
        if k == "not":
            return z3.Not(self.encode(e[1]))
        if k == "and":
            return z3.And(self.encode(e[1]), self.encode(e[2]))
        if k == "or":
            return z3.Or(self.encode(e[1]), self.encode(e[2]))
        if k == "var":
            return self.opaque("truthy:" + to_source(e))
        if k == "cmp":
            op, a, b = e[1], e[2], e[3]
            if a[0] in ("var", "lit") and b[0] in ("var", "lit"):
                if op in ("==", "!=") and any(x[0] == "lit" and isinstance(x[1], bool) for x in (a, b)):
                    eq = self.opaque(to_source(("cmp", "==", a, b)))  # boolean comparison: truthiness rules
                    return eq if op == "==" else z3.Not(eq)
                Sa, Pa, Na = self.term(a)
                Sb, Pb, Nb = self.term(b)
                both = z3.And(Pa, Pb)
                if op in ("==", "!="):
                    eq = z3.Or(z3.And(both, Na == Nb), z3.And(z3.Not(both), Sa == Sb))
                    # A variable may hold a boolean, which compares by truthiness: stay sound.
                    maybe_bool = [z3.Bool(f"B[{to_source(x)}]") for x in (a, b) if x[0] == "var"]
                    lits = [x[1] for x in (a, b) if x[0] == "lit"]
                    if maybe_bool:
                        from ..template.expr import as_bool
                        # bool vs a word that is not boolean-like ("admin") is always False
                        bool_case = z3.BoolVal(False) if lits and as_bool(lits[0]) is None \
                            else self.opaque(to_source(("cmp", "==", a, b)))
                        eq = z3.If(z3.Or(*maybe_bool), bool_case, eq)
                    return eq if op == "==" else z3.Not(eq)
                if op in ("<", "<=", ">", ">="):
                    num = {"<": Na < Nb, "<=": Na <= Nb, ">": Na > Nb, ">=": Na >= Nb}[op]
                    txt = {"<": Sa < Sb, "<=": Sa <= Sb, ">": Sa > Sb, ">=": Sa >= Sb}[op]
                    return z3.Or(z3.And(both, num), z3.And(z3.Not(both), txt))
                if op == "startswith":
                    return z3.PrefixOf(Sb, Sa)
                if op == "endswith":
                    return z3.SuffixOf(Sb, Sa)
                if op in ("in", "not in", "contains"):
                    item, box = (a, b) if op != "contains" else (b, a)
                    if box[0] == "lit" and isinstance(box[1], (list, range)):
                        r = z3.Or(*[self.encode(("cmp", "==", item, ("lit", x))) for x in box[1]]) \
                            if len(box[1]) else z3.BoolVal(False)
                    else:
                        Si, Sbox = self.term(item)[0], self.term(box)[0]
                        r = z3.Contains(Sbox, Si)
                        if box[0] == "var":  # a list-valued variable uses membership instead
                            r = z3.If(z3.Bool(f"L[{to_source(box)}]"), self.opaque(to_source(e)), r)
                    return z3.Not(r) if op == "not in" else r
            return self.opaque(to_source(e))
        return self.opaque(to_source(e))


@dataclass
class Finding:
    line: int
    message: str


def unreachable_branches(template: Template, backend: Optional[str] = None) -> List[Finding]:
    be = _Z3Backend() if (backend in (None, "z3") and HAVE_Z3) else _SatBackend()
    findings: List[Finding] = []

    def line_of(node) -> int:
        return node.source.text.count("\n", 0, node.pos) + 1

    def walk(nodes, path: List[Any]) -> None:
        path = list(path)
        for n in nodes:
            if isinstance(n, If):
                prior: List[Any] = []
                for i, (cond, body) in enumerate(n.branches):
                    c = be.encode(cond)
                    reach = be.sat(path + [be.Not(p) for p in prior] + [c])
                    label = "IF" if i == 0 else f"ELIF #{i}"
                    if reach is False:
                        why = "can never be true" if i == 0 else "is never reached (earlier conditions cover it)"
                        findings.append(Finding(line_of(n), f"{label} {to_source(cond)} {why}"))
                    walk(body, path + [be.Not(p) for p in prior] + [c])
                    prior.append(c)
                if n.orelse is not None:
                    reach = be.sat(path + [be.Not(p) for p in prior])
                    if reach is False:
                        findings.append(Finding(line_of(n), "ELSE is never reached (the conditions always hold)"))
                    walk(n.orelse, path + [be.Not(p) for p in prior])
            elif isinstance(n, (Block, For)):
                walk(n.children, [])
            elif isinstance(n, Set):
                path = []

    walk(template.nodes, [])
    return findings


# ---------------------------------------------------------------------------
# Rename injectivity
# ---------------------------------------------------------------------------


@dataclass
class InjectivityResult:
    status: str                     # "injective" | "collision" | "possible-collision" | "unknown"
    detail: str
    witness: Optional[Tuple[str, str, str]] = None  # (name1, name2, common target)


def _z3_charset(cs: CharSet):
    parts = [z3.Range(chr(lo), chr(min(hi, Z3_MAX_CHAR))) for lo, hi in cs.ranges if lo <= Z3_MAX_CHAR]
    if not parts:
        return z3.Empty(z3.ReSort(z3.StringSort()))
    return parts[0] if len(parts) == 1 else z3.Union(*parts)


def _item_re(it):
    from ..automata.glob import NOT_SLASH

    k = it[0]
    allc = z3.AllChar(z3.ReSort(z3.StringSort()))
    if k == "lit":
        return z3.Re(it[1])
    if k == "star":
        return z3.Star(_z3_charset(NOT_SLASH))
    if k == "any":
        return _z3_charset(NOT_SLASH)
    if k == "dstar":
        return z3.Star(allc)
    if k == "dirs":
        return z3.Union(z3.Re(""), z3.Concat(z3.Star(allc), z3.Re("/")))
    if k == "class":
        return _z3_charset(it[1])
    if k == "alt":
        opts = [_seq_re(o) for o in it[1]]
        return opts[0] if len(opts) == 1 else z3.Union(*opts)
    raise ValueError(k)


def _seq_re(items):
    rs = [_item_re(i) for i in items]
    if not rs:
        return z3.Re("")
    return rs[0] if len(rs) == 1 else z3.Concat(*rs)


def rename_injectivity(find: str, target: str, ignore_case: bool = False) -> InjectivityResult:
    from ..automata.glob import Glob, parse_target
    from ..engines.rename import RenameRule

    rule = RenameRule(find, target, ignore_case)
    if rule.glob is None:
        return InjectivityResult("unknown", "plain substring rules are checked on the actual files only")
    if not HAVE_Z3:
        return InjectivityResult("unknown", "install z3-solver to prove rename rules collision-free")
    if ignore_case:
        return InjectivityResult("unknown", "case-insensitive rules are not modelled")
    g: Glob = rule.glob
    pieces = parse_target(target, g.ncaptures)
    # Top-level captures in regex group order; captures inside {…} are not modelled.
    top: List[int] = []
    group = 0
    for it in g.items:
        if it[0] == "lit":
            continue
        group += 1
        top.append(group)
        if it[0] == "alt":
            from ..automata.glob import _count_captures
            group += sum(_count_captures(o) for o in it[1])
    referenced = {p for p in pieces if isinstance(p, int) and p > 0}
    if not referenced <= set(top):
        return InjectivityResult("unknown", "targets that reuse captures nested inside {…} are not modelled")

    def build(tag: str, nice: bool):
        caps: Dict[int, Any] = {}
        cons = []
        parts = []
        gi = 0
        for it in g.items:
            if it[0] == "lit":
                parts.append(z3.StringVal(it[1]))
                continue
            gi = top[len(caps)]
            v = z3.String(f"{tag}{gi}")
            caps[gi] = v
            cons.append(z3.InRe(v, _item_re(it)))
            if nice:
                cons.append(z3.InRe(v, z3.Star(z3.Union(z3.Range("a", "z"), z3.Range("0", "9"), z3.Re("_")))))
                if it[0] in ("star", "dstar"):
                    cons.append(z3.Length(v) > 0)
            parts.append(v)
        name = parts[0] if len(parts) == 1 else z3.Concat(*parts)
        tparts = []
        for p in pieces:
            if isinstance(p, str):
                tparts.append(z3.StringVal(p))
            elif p == 0:
                tparts.append(name)
            else:
                tparts.append(caps[p])
        tgt = tparts[0] if len(tparts) == 1 else (z3.Concat(*tparts) if tparts else z3.StringVal(""))
        return name, tgt, cons

    # 1. Is the pattern ambiguous (some name splits into captures in two ways)?  If not,
    #    the solver's parse is the only parse, so its answers are exact.
    n1, _, c1 = build("x", False)
    n2, _, c2 = build("y", False)
    caps_x = [z3.String(f"x{g_}") for g_ in top]
    caps_y = [z3.String(f"y{g_}") for g_ in top]
    s = z3.Solver()
    s.set("timeout", Z3_TIMEOUT_MS)
    s.add(*c1, *c2, n1 == n2, z3.Or(*[a != b for a, b in zip(caps_x, caps_y)]))
    amb = s.check()
    ambiguous_example = s.model().eval(n1).as_string() if amb == z3.sat else None

    # 2. Search for two names with one target; re-check each witness against the real
    #    (greedy) matcher and block spurious ones (counterexample-guided refinement).
    blocked: List[Tuple[str, str]] = []
    spurious: Optional[Tuple[str, str, str]] = None
    for nice in (True, False):
        for _ in range(6):
            n1, t1, c1 = build("x", nice)
            n2, t2, c2 = build("y", nice)
            s = z3.Solver()
            s.set("timeout", Z3_TIMEOUT_MS)
            s.add(*c1, *c2, n1 != n2, t1 == t2, z3.Length(n1) > 0, z3.Length(n2) > 0)
            for a, b in blocked:
                s.add(z3.Or(n1 != z3.StringVal(a), n2 != z3.StringVal(b)))
            r = s.check()
            if r != z3.sat:
                break
            m = s.model()
            a, b = m.eval(n1).as_string(), m.eval(n2).as_string()
            try:
                ra, rb = rule.apply(a), rule.apply(b)
            except Exception:
                ra = rb = None
            if ra is not None and ra == rb and a != b:
                return InjectivityResult("collision", f"{a!r} and {b!r} would both become {ra!r}", (a, b, ra))
            spurious = spurious or (a, b, m.eval(t1).as_string())
            blocked.append((a, b))
        if r == z3.unknown and not nice:
            return InjectivityResult("unknown", f"solver gave up ({s.reason_unknown()})")
        if r == z3.unsat and not nice and not blocked:
            return InjectivityResult("injective", "proved: no two distinct names can map to the same target")
    if amb == z3.unsat and spurious is None:
        return InjectivityResult("injective", "proved: no two distinct names can map to the same target")
    note = (f"the pattern is ambiguous ({ambiguous_example!r} can be split into captures more than one way) and "
            "the proof does not model greedy splitting; " if ambiguous_example is not None else "")
    return InjectivityResult("possible-collision",
                             note + "no real collision was found among the candidates checked "
                             f"(e.g. {spurious[0]!r} vs {spurious[1]!r})" if spurious else note + "inconclusive",
                             spurious)


# ---------------------------------------------------------------------------
# Rule interactions
# ---------------------------------------------------------------------------


def rule_interactions(rules: Sequence[Tuple[str, str]]) -> List[str]:
    notes: List[str] = []
    finds = [f for f, _ in rules]
    if not finds or any(not f for f in finds):
        return notes
    ac = AhoCorasick(finds)
    for i, (_, r) in enumerate(rules):
        if not r:
            continue
        hits = sorted({idx for _, idx in ac.iter_all(r)})
        for j in hits:
            notes.append(f"rule {i + 1} writes {r!r}, which contains rule {j + 1}'s pattern {finds[j]!r}: "
                         f"sanstr applies rules simultaneously, so this output is NOT re-scanned "
                         f"(running the rules one after another would give a different result)")
    for i, f in enumerate(finds):
        for j, g in enumerate(finds):
            if i != j and f != g and f in g:
                notes.append(f"pattern {f!r} (rule {i + 1}) occurs inside {g!r} (rule {j + 1}): "
                             f"where both match, the longer one wins")
    return notes
