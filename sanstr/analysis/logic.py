"""A small propositional SAT solver: Tseitin CNF + DPLL with unit propagation.

This is the zero-dependency fallback for :mod:`sanstr.analysis.checks` when
Z3 is not installed.  Formulas are tuples::

    ("var", name) | ("const", bool) | ("not", f) | ("and", f, g) | ("or", f, g)

``tseitin`` produces an equisatisfiable CNF in linear size by naming every
sub-formula with a fresh variable; ``dpll`` decides it with unit
propagation, pure-literal elimination and most-frequent-variable branching.
"""

from __future__ import annotations

from collections import Counter
from typing import Dict, List, Optional, Tuple

Formula = tuple
Clause = Tuple[int, ...]

TRUE: Formula = ("const", True)
FALSE: Formula = ("const", False)


def Not(f: Formula) -> Formula:
    if f[0] == "const":
        return ("const", not f[1])
    if f[0] == "not":
        return f[1]
    return ("not", f)


def And(*fs: Formula) -> Formula:
    out: Optional[Formula] = None
    for f in fs:
        if f == FALSE:
            return FALSE
        if f == TRUE:
            continue
        out = f if out is None else ("and", out, f)
    return out if out is not None else TRUE


def Or(*fs: Formula) -> Formula:
    out: Optional[Formula] = None
    for f in fs:
        if f == TRUE:
            return TRUE
        if f == FALSE:
            continue
        out = f if out is None else ("or", out, f)
    return out if out is not None else FALSE


def tseitin(f: Formula) -> Tuple[List[Clause], Dict[str, int]]:
    names: Dict[str, int] = {}
    clauses: List[Clause] = []
    counter = [0]

    def fresh() -> int:
        counter[0] += 1
        return counter[0]

    memo: Dict[int, int] = {}

    def enc(g: Formula) -> int:
        key = id(g)
        if key in memo:
            return memo[key]
        k = g[0]
        if k == "var":
            if g[1] not in names:
                names[g[1]] = fresh()
            v = names[g[1]]
        elif k == "const":
            v = fresh()
            clauses.append((v,) if g[1] else (-v,))
        elif k == "not":
            v = -enc(g[1])
        else:
            a, b = enc(g[1]), enc(g[2])
            v = fresh()
            if k == "and":   # v <-> a & b
                clauses.extend([(-v, a), (-v, b), (v, -a, -b)])
            else:            # v <-> a | b
                clauses.extend([(v, -a), (v, -b), (-v, a, b)])
        memo[key] = v
        return v

    clauses.append((enc(f),))
    return clauses, names


def dpll(clauses: List[Clause]) -> Optional[Dict[int, bool]]:
    """A satisfying assignment, or None if unsatisfiable."""
    return _solve([list(c) for c in clauses], {})


def _solve(clauses: List[List[int]], assign: Dict[int, bool]) -> Optional[Dict[int, bool]]:
    clauses, assign = _simplify(clauses, dict(assign))
    if clauses is None:
        return None
    while True:
        unit = next((c[0] for c in clauses if len(c) == 1), None)
        if unit is None:
            break
        assign[abs(unit)] = unit > 0
        clauses, assign = _simplify(clauses, assign)
        if clauses is None:
            return None
    if not clauses:
        return assign
    lits = Counter(l for c in clauses for l in c)
    pure = [l for l in lits if -l not in lits]
    if pure:
        for l in pure:
            assign[abs(l)] = l > 0
        return _solve(clauses, assign)
    var = abs(max(lits, key=lambda l: lits[l] + lits.get(-l, 0)))
    for value in (True, False):
        trial = dict(assign)
        trial[var] = value
        r = _solve(clauses, trial)
        if r is not None:
            return r
    return None


def _simplify(clauses: List[List[int]], assign: Dict[int, bool]):
    out = []
    for c in clauses:
        keep = []
        sat = False
        for l in c:
            v = assign.get(abs(l))
            if v is None:
                keep.append(l)
            elif v == (l > 0):
                sat = True
                break
        if sat:
            continue
        if not keep:
            return None, assign
        out.append(keep)
    return out, assign


def satisfiable(f: Formula) -> Optional[Dict[str, bool]]:
    clauses, names = tseitin(f)
    model = dpll(clauses)
    if model is None:
        return None
    return {n: model.get(v, False) for n, v in names.items()}
