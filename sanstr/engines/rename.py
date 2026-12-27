"""File renaming: glob patterns with captures, validated plans, safe execution.

A rename rule ``pattern->target`` defines a partial function f on file
names.  sanstr treats a run as a *plan* — the finite map {src ↦ f(src)} over
the files actually present — and checks it before touching the disk:

1. **Totality of names**  every target is a non-empty relative path that
                          stays inside the output root.
2. **Injectivity**        no two sources map to one target (on a case-
                          insensitive filesystem, targets are compared
                          case-folded).
3. **No clobbering**      a target may not overwrite an existing file that
                          is not itself being moved away (unless --force).

Executing an injective plan in place is the *parallel move* problem known
from register allocation: the functional graph src → dst consists of chains
(executed from the free end backwards) and cycles (a → b → a), and each cycle
is broken with exactly one temporary name.  Every completed step is logged so
a failure part-way is rolled back in reverse order.

Whether a rule could ever collide on *any* set of names is a question about
languages, not files; :mod:`sanstr.analysis` answers it with an SMT solver.
"""

from __future__ import annotations

import os
import posixpath
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..automata.glob import Glob, expand_target, parse_target
from ..errors import PatternError, PlanError
from ..fs import case_insensitive_fs, copy_file, walk
from ..template import safe_relative


@dataclass
class RenameRule:
    find: str
    target: str
    ignore_case: bool = False
    glob: Optional[Glob] = field(init=False, default=None)

    def __post_init__(self) -> None:
        if not self.find:
            raise PatternError("the pattern side of a rename rule is empty")
        g = Glob(self.find, self.ignore_case)
        if g.has_wildcards:
            self.glob = g
            self._pieces = parse_target(self.target, g.ncaptures)
        self.anchored = "/" in self.find

    def apply(self, rel: str) -> Optional[str]:
        """New relative path for ``rel``, or None if the rule does not apply."""
        head, _, base = rel.rpartition("/")
        subject = rel if self.anchored else base
        if self.glob is not None:
            caps = self.glob.match(subject)
            if caps is None:
                return None
            new = expand_target(self._pieces, subject, caps)
        else:
            if self.ignore_case:
                low = subject.lower()
                if self.find.lower() not in low:
                    return None
                out, i, f = [], 0, self.find.lower()
                while True:
                    k = low.find(f, i)
                    if k < 0:
                        out.append(subject[i:])
                        break
                    out.append(subject[i:k])
                    out.append(self.target)
                    i = k + len(f)
                new = "".join(out)
            else:
                if self.find not in subject:
                    return None
                new = subject.replace(self.find, self.target)
        if not self.anchored and head:
            new = head + "/" + new
        return safe_relative(new)


@dataclass
class Plan:
    root: Path
    out_root: Path
    moves: List[Tuple[str, str]]          # (src rel, dst rel), identity moves removed
    untouched: List[str]                  # files the rule did not match
    in_place: bool
    case_insensitive: bool

    def key(self, rel: str) -> str:
        return rel.casefold() if self.case_insensitive else rel


def make_plan(root: Path, rule: RenameRule, out_root: Optional[Path] = None, *, include: Sequence[str] = (),
              exclude: Sequence[str] = (), force: bool = False) -> Plan:
    root = Path(root)
    if not root.exists():
        raise PlanError(f"input not found: {root}")
    root_dir = root.parent if root.is_file() else root
    out = Path(out_root) if out_root is not None else root_dir
    in_place = out.resolve() == root_dir.resolve()
    if root.is_file():
        files = [(root.name, root)]
    else:
        files = list(walk(root, include, exclude, skip=[] if in_place else [out]))
    ci = case_insensitive_fs(out if out.exists() else root_dir)
    moves, untouched = [], []
    for rel, _full in files:
        dst = rule.apply(rel)
        if dst is None or dst == rel:
            untouched.append(rel)
        else:
            moves.append((rel, dst))
    plan = Plan(root_dir, out, moves, untouched, in_place, ci)
    validate(plan, force=force)
    return plan


def validate(plan: Plan, force: bool = False) -> None:
    k = plan.key
    by_dst: Dict[str, str] = {}
    for src, dst in plan.moves:
        kd = k(dst)
        if kd in by_dst:
            raise PlanError(
                f"two files would be renamed to {dst!r}: {by_dst[kd]!r} and {src!r}",
                hint="the rule is not injective on these names; keep more of the name with another '*' capture",
            )
        by_dst[kd] = src
    moving = {k(s) for s, _ in plan.moves}
    stay = {k(u) for u in plan.untouched}
    for src, dst in plan.moves:
        kd = k(dst)
        if plan.in_place:
            # A target is free if nothing is there, or whatever is there moves away.
            occupied = kd in stay or (kd not in moving and (plan.out_root / dst).exists())
            if occupied and not force and not _same_file_case_rename(plan, src, dst):
                raise PlanError(f"renaming {src!r} to {dst!r} would overwrite an existing file",
                                hint="pass --force to allow overwriting")
        else:
            if kd in stay:
                raise PlanError(f"{src!r} → {dst!r} collides with the unchanged file {by_dst.get(kd, dst)!r} "
                                f"copied to the output", hint="use --only-matching to copy only renamed files")
            if (plan.out_root / dst).exists() and not force:
                raise PlanError(f"output file {dst!r} already exists", hint="pass --force to overwrite")


def _same_file_case_rename(plan: Plan, src: str, dst: str) -> bool:
    return plan.case_insensitive and src.casefold() == dst.casefold()


def sequentialize(moves: Sequence[Tuple[str, str]], key: Callable[[str], str] = lambda s: s,
                  temp: Optional[Callable[[str], str]] = None) -> List[Tuple[str, str]]:
    """Order a parallel move so no step overwrites a pending source.

    Chains are emitted from their free end; each remaining cycle is broken
    with one temporary.  O(n) steps for n moves.
    """
    counter = [0]

    def _temp(src: str) -> str:
        counter[0] += 1
        d = posixpath.dirname(src)
        name = f".sanstr-mv-{uuid.uuid4().hex[:8]}-{counter[0]}"
        return posixpath.join(d, name) if d else name

    temp = temp or _temp
    pending: Dict[str, Tuple[str, str]] = {}  # key(src) -> (src, dst)
    for s, d in moves:
        if s != d:
            pending[key(s)] = (s, d)
    steps: List[Tuple[str, str]] = []
    # Case-only renames on a case-insensitive FS (a → A) go through a temp too.
    for ks, (s, d) in list(pending.items()):
        if key(d) == ks:
            t = temp(s)
            steps.append((s, t))
            del pending[ks]
            pending[key(t)] = (t, d)
    while pending:
        progressed = False
        for ks, (s, d) in list(pending.items()):
            if key(d) not in pending:
                steps.append((s, d))
                del pending[ks]
                progressed = True
        if not progressed:  # only cycles remain: break one
            ks, (s, d) = next(iter(pending.items()))
            t = temp(s)
            steps.append((s, t))
            del pending[ks]
            pending[key(t)] = (t, d)
    return steps


def execute(plan: Plan, *, only_matching: bool = False, force: bool = False) -> List[Tuple[str, str]]:
    """Carry out a validated plan.  Returns the moves performed."""
    if not plan.in_place:
        for src, dst in plan.moves:
            copy_file(plan.root / src, plan.out_root / dst)
        if not only_matching:
            for rel in plan.untouched:
                copy_file(plan.root / rel, plan.out_root / rel)
        return list(plan.moves)
    steps = sequentialize(plan.moves, plan.key)
    done: List[Tuple[str, str]] = []
    try:
        for s, d in steps:
            src, dst = plan.root / s, plan.root / d
            if dst.exists() and not force and not (plan.case_insensitive and _samefile(src, dst)):
                raise PlanError(f"refusing to overwrite {d!r} (it appeared after planning)")
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(str(src), str(dst)) if force else os.rename(str(src), str(dst))
            done.append((s, d))
    except BaseException:
        for s, d in reversed(done):
            try:
                os.rename(str(plan.root / d), str(plan.root / s))
            except OSError:
                pass
        raise
    return list(plan.moves)


def _samefile(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(str(a), str(b))
    except OSError:
        return False
