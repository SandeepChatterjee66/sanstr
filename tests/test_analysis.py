import itertools
import random

import pytest

from sanstr.analysis import logic
from sanstr.analysis.checks import HAVE_Z3, rename_injectivity, rule_interactions, unreachable_branches
from sanstr.template import Template

needs_z3 = pytest.mark.skipif(not HAVE_Z3, reason="z3-solver not installed")


def rand_formula(rng, vars_, depth):
    if depth == 0 or rng.random() < 0.3:
        return ("var", rng.choice(vars_)) if rng.random() < 0.9 else ("const", rng.random() < 0.5)
    k = rng.choice(["not", "and", "or"])
    if k == "not":
        return ("not", rand_formula(rng, vars_, depth - 1))
    return (k, rand_formula(rng, vars_, depth - 1), rand_formula(rng, vars_, depth - 1))


def ev(f, m):
    k = f[0]
    if k == "var":
        return m[f[1]]
    if k == "const":
        return f[1]
    if k == "not":
        return not ev(f[1], m)
    a, b = ev(f[1], m), ev(f[2], m)
    return (a and b) if k == "and" else (a or b)


def test_dpll_matches_brute_force():
    rng = random.Random(8)
    vars_ = ["p", "q", "r", "s"]
    for _ in range(600):
        f = rand_formula(rng, vars_, 5)
        brute = any(ev(f, dict(zip(vars_, bits))) for bits in itertools.product([False, True], repeat=4))
        model = logic.satisfiable(f)
        assert (model is not None) == brute
        if model is not None:
            assert ev(f, {v: model.get(v, False) for v in vars_})


DEAD = """\
{{ IF $$age > 18 }}adult{{ ELIF $$age > 30 }}never{{ ELSE }}minor{{ ENDIF }}
{{ IF $$x }}a{{ ELIF $$x }}dead{{ ENDIF }}
{{ IF $$r == "a" and $$r == "b" }}dead{{ ENDIF }}
{{ IF $$n startswith "Dr" }}{{ IF $$n == "Mr X" }}dead{{ ENDIF }}{{ ENDIF }}
{{ IF $$f == true }}t{{ ELIF $$f == false }}f{{ ELSE }}other{{ ENDIF }}
"""


@needs_z3
def test_unreachable_z3():
    msgs = [f"{f.line}:{f.message}" for f in unreachable_branches(Template(DEAD), "z3")]
    assert any(m.startswith("1:ELIF #1 $$age > 30") for m in msgs)
    assert any(m.startswith("2:ELIF #1 $$x") for m in msgs)
    assert any(m.startswith("3:IF") for m in msgs)
    assert any(m.startswith("4:IF $$n == 'Mr X'") for m in msgs)
    assert not any(m.startswith("5:") for m in msgs)  # "maybe" is neither true nor false: ELSE is live


def test_unreachable_dpll_is_sound_subset():
    msgs = [f.line for f in unreachable_branches(Template(DEAD), "dpll")]
    assert msgs == [2]  # only the purely propositional case


def test_set_and_loops_reset_path():
    t = Template('{{ IF $$a == 1 }}{{ SET a = 2 }}{{ IF $$a == 2 }}live{{ ENDIF }}{{ ENDIF }}')
    assert unreachable_branches(t) == []


@needs_z3
@pytest.mark.parametrize("find,target,status", [
    ("IMG_*.jpg", "photo-*.jpg", "injective"),
    ("*.txt", "*.md", "injective"),
    ("*_*.txt", "*.txt", "collision"),
    ("*.{jpg,png}", "*.img", "collision"),
    ("*_*", "{2}_{1}", "possible-collision"),  # injective only under greedy splitting
])
def test_rename_injectivity(find, target, status):
    r = rename_injectivity(find, target)
    assert r.status == status, r.detail
    if status == "collision":
        from sanstr.engines.rename import RenameRule
        a, b, common = r.witness
        rule = RenameRule(find, target)
        assert a != b and rule.apply(a) == rule.apply(b) == common


def test_rule_interactions():
    notes = rule_interactions([("a", "b"), ("b", "c")])
    assert any("NOT re-scanned" in n for n in notes)
    assert rule_interactions([("x", "y")]) == []
