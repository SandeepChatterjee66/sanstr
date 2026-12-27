import random

import pytest

from sanstr.engines.rename import RenameRule, execute, make_plan, sequentialize
from sanstr.errors import PlanError


def files(root, names):
    for n in names:
        p = root / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(n)


def tree(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_rule_apply():
    assert RenameRule("*.txt", "*.md").apply("d/a.txt") == "d/a.md"
    assert RenameRule("IMG_*.{jpg,png}", "photo-*.*").apply("IMG_1.png") == "photo-1.png"
    assert RenameRule("*_*.txt", "{2}_{1}.txt").apply("a_b.txt") == "b_a.txt"
    assert RenameRule("*report*", "reports/*report*").apply("q1-report-final") == "reports/q1-report-final"
    assert RenameRule("old", "new").apply("my_old_file") == "my_new_file"
    assert RenameRule("OLD", "new", ignore_case=True).apply("my_Old_file") == "my_new_file"
    assert RenameRule("*.txt", "*.md").apply("a.log") is None
    with pytest.raises(PlanError):
        RenameRule("*", "../*").apply("x")


def test_copy_mode(tmp_path):
    src, out = tmp_path / "in", tmp_path / "out"
    files(src, ["a.txt", "b.txt", "keep.log", "d/c.txt"])
    plan = make_plan(src, RenameRule("*.txt", "*.bak"), out)
    execute(plan)
    assert tree(out) == ["a.bak", "b.bak", "d/c.bak", "keep.log"]
    assert tree(src) == ["a.txt", "b.txt", "d/c.txt", "keep.log"]  # input untouched
    out2 = tmp_path / "only"
    execute(make_plan(src, RenameRule("*.txt", "*.bak"), out2), only_matching=True)
    assert tree(out2) == ["a.bak", "b.bak", "d/c.bak"]


def test_collisions_are_refused(tmp_path):
    files(tmp_path, ["a_1.txt", "a_2.txt"])
    with pytest.raises(PlanError, match="two files would be renamed"):
        make_plan(tmp_path, RenameRule("*_*.txt", "*.txt"))
    files(tmp_path, ["x.md", "x.txt"])
    with pytest.raises(PlanError, match="overwrite"):
        make_plan(tmp_path, RenameRule("x.txt", "x.md"))


def test_in_place_cycles(tmp_path):
    files(tmp_path, ["a", "b", "c"])
    rule_map = {"a": "b", "b": "c", "c": "a"}

    class Cycle(RenameRule):
        def apply(self, rel):
            return rule_map.get(rel)

    plan = make_plan(tmp_path, Cycle("x", "y"))
    execute(plan)
    assert (tmp_path / "b").read_text() == "a"
    assert (tmp_path / "c").read_text() == "b"
    assert (tmp_path / "a").read_text() == "c"
    assert tree(tmp_path) == ["a", "b", "c"]


def test_swap_via_glob(tmp_path):
    files(tmp_path, ["x_y", "y_x"])
    execute(make_plan(tmp_path, RenameRule("*_*", "{2}_{1}")))
    assert (tmp_path / "x_y").read_text() == "y_x" and (tmp_path / "y_x").read_text() == "x_y"


def test_case_only_rename(tmp_path):
    files(tmp_path, ["readme.md"])
    execute(make_plan(tmp_path, RenameRule("readme.md", "README.md")))
    assert [p.name for p in tmp_path.iterdir()] == ["README.md"]


def test_sequentialize_simulation():
    """Random injective maps on a simulated filesystem: every file ends at its target."""
    rng = random.Random(4)
    for _ in range(500):
        n = rng.randint(1, 8)
        names = [f"f{i}" for i in range(n + 3)]
        srcs = rng.sample(names, n)
        dsts = rng.sample(names, n)
        moves = list(zip(srcs, dsts))
        # existing non-moving files must not be targets (validated elsewhere)
        fs = {s: s for s in srcs}
        occupied_by_others = set(names) - set(srcs)
        if any(d in occupied_by_others for d in dsts):
            continue
        for s, d in sequentialize(moves):
            assert d not in fs, f"overwrite {d}"
            fs[d] = fs.pop(s)
        assert {v: k for k, v in fs.items()} == dict(moves) | {s: s for s, d in moves if s == d}
