import io
import os
import random

import pytest

from sanstr import Replacer, split_rule
from sanstr.engines.batch import replace_paths
from sanstr.engines.replace import read_chunks
from sanstr.errors import PatternError, PlanError


def test_split_rule():
    assert split_rule("a->b") == ("a", "b")
    assert split_rule(" a -> b ") == ("a", "b")
    assert split_rule('" a"->"b "') == (" a", "b ")
    assert split_rule("x\\->y->z") == ("x->y", "z")
    assert split_rule("a->") == ("a", "")
    with pytest.raises(PatternError):
        split_rule("no arrow")


def test_simultaneous_not_sequential():
    assert Replacer([("a", "b"), ("b", "a")]).sub("abba") == ("baab", 4)
    assert Replacer([("cat", "dog"), ("category", "class")]).sub("category cat") == ("class dog", 2)


@pytest.mark.parametrize("engine", ["builtin", "kmp", "horspool", "trie", "aho"])
def test_single_literal_engines_agree(engine):
    rng = random.Random(5)
    for _ in range(500):
        p = "".join(rng.choice("ab") for _ in range(rng.randint(1, 3)))
        t = "".join(rng.choice("abc") for _ in range(rng.randint(0, 40)))
        expected = (t.replace(p, "X"), t.count(p))
        assert Replacer([(p, "X")], engine=engine).sub(t) == expected


def test_multi_engines_agree():
    rng = random.Random(6)
    for _ in range(800):
        rules = {"".join(rng.choice("ab") for _ in range(rng.randint(1, 4))): str(i) for i in range(rng.randint(1, 5))}
        t = "".join(rng.choice("abc") for _ in range(rng.randint(0, 50)))
        a = Replacer(list(rules.items()), engine="trie").sub(t)
        b = Replacer(list(rules.items()), engine="aho").sub(t)
        assert a == b


def test_flags():
    assert Replacer([("cat", "dog")], word=True).sub("cat concat cat.") == ("dog concat dog.", 2)
    assert Replacer([("cat", "dog")], ignore_case=True).sub("Cat CAT") == ("dog dog", 2)
    assert Replacer([("cat", "dog")], ignore_case=True, preserve_case=True).sub("cat Cat CAT") == ("dog Dog DOG", 3)
    assert Replacer([(r"(\w+)@(\w+)", r"\2 at \1")], regex=True).sub("me@host") == ("host at me", 1)
    rx = Replacer([(r"\d+", "N"), (r"[a-z]+", "W")], regex=True)
    assert rx.sub("ab 12 c3") == ("W N WN", 4)
    with pytest.raises(PatternError):
        Replacer([("a", "1"), ("A", "2")], ignore_case=True)
    with pytest.raises(PatternError):
        Replacer([("(", "x")], regex=True)


@pytest.mark.parametrize("rules,word,ic", [
    ([("ab", "X")], False, False),
    ([("abc", "1"), ("bca", "22"), ("c", "")], False, False),
    ([("ab", "Z"), ("b", "Y")], True, False),
    ([("aB", "q")], False, True),
])
def test_streaming_equals_whole(rules, word, ic):
    rng = random.Random(9)
    rep = Replacer(rules, word=word, ignore_case=ic)
    for _ in range(300):
        text = "".join(rng.choice("abcB ") for _ in range(rng.randint(0, 120)))
        whole = rep.sub(text)
        cuts = sorted(rng.sample(range(len(text) + 1), min(len(text) + 1, rng.randint(0, 8))))
        chunks, prev = [], 0
        for c in cuts + [len(text)]:
            chunks.append(text[prev:c])
            prev = c
        stats = {}
        assert "".join(rep.stream(chunks, stats)) == whole[0]
        assert stats["replacements"] == whole[1]


def test_read_chunks_utf8_boundaries():
    data = "héllo wörld ✓".encode() + b"\xff"
    pieces = list(read_chunks(io.BytesIO(data), 3))
    assert "".join(pieces).encode("utf-8", "surrogateescape") == data


def make_tree(root):
    (root / "sub").mkdir(parents=True)
    (root / "a.txt").write_text("old old\n")
    (root / "sub" / "b.py").write_text("nothing here\n")
    (root / "bin.dat").write_bytes(b"old\0old")
    (root / "latin.txt").write_bytes(b"old \xe9t\xe9\n")  # not valid UTF-8
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("old")


def test_tree_copy_mode(tmp_path):
    src, out = tmp_path / "src", tmp_path / "out"
    make_tree(src)
    rep = Replacer([("old", "new")])
    report = replace_paths(rep, src, out)
    assert (out / "a.txt").read_text() == "new new\n"
    assert (out / "sub" / "b.py").read_text() == "nothing here\n"          # mirrored
    assert (out / "bin.dat").read_bytes() == b"old\0old"                    # binary untouched
    assert (out / "latin.txt").read_bytes() == b"new \xe9t\xe9\n"          # bytes preserved
    assert not (out / ".git").exists()
    assert report.replacements == 3 and len(report.changed) == 2


def test_tree_in_place_with_backup_and_mtime(tmp_path):
    make_tree(tmp_path)
    untouched = tmp_path / "sub" / "b.py"
    before = os.stat(untouched).st_mtime_ns
    os.chmod(tmp_path / "a.txt", 0o640)
    replace_paths(Replacer([("old", "new")]), tmp_path, None, in_place=True, backup=".orig")
    assert (tmp_path / "a.txt").read_text() == "new new\n"
    assert (tmp_path / "a.txt.orig").read_text() == "old old\n"
    assert os.stat(tmp_path / "a.txt").st_mode & 0o777 == 0o640              # permissions kept
    assert os.stat(untouched).st_mtime_ns == before                         # not rewritten
    assert not list(tmp_path.rglob("*.sanstr-tmp"))


def test_dry_run_diff_and_filters(tmp_path):
    make_tree(tmp_path)
    report = replace_paths(Replacer([("old", "new")]), tmp_path, None, in_place=True, dry_run=True, diff=True,
                           include=["*.txt"], exclude=["latin*"])
    assert [r.rel for r in report.results] == ["a.txt"]
    assert "-old old\n+new new\n" in report.results[0].diff
    assert (tmp_path / "a.txt").read_text() == "old old\n"


def test_output_inside_input_is_skipped(tmp_path):
    (tmp_path / "x.txt").write_text("old")
    out = tmp_path / "out"
    replace_paths(Replacer([("old", "new")]), tmp_path, out)
    replace_paths(Replacer([("old", "new")]), tmp_path, out)  # second run must not recurse into out/out
    assert not (out / "out").exists()


def test_streaming_files_and_jobs(tmp_path):
    big = tmp_path / "big.txt"
    big.write_text("ab" * 50000 + "\n")
    rep = Replacer([("ba", "X")])
    r = replace_paths(rep, big, None, in_place=True, stream_threshold=1000)
    assert r.replacements == 49999 and big.read_text() == "a" + "X" * 49999 + "b\n"
    for i in range(6):
        (tmp_path / f"f{i}.txt").write_text("q" * i)
    r = replace_paths(Replacer([("q", "Q")]), tmp_path, tmp_path / "o", jobs=2, include=["f*"])
    assert [x.rel for x in r.results] == [f"f{i}.txt" for i in range(6)]
    assert (tmp_path / "o" / "f5.txt").read_text() == "QQQQQ"


def test_errors(tmp_path):
    with pytest.raises(PlanError):
        replace_paths(Replacer([("a", "b")]), tmp_path / "missing", tmp_path / "o")
    with pytest.raises(PlanError):
        replace_paths(Replacer([("a", "b")]), tmp_path, None)


def test_preserve_case_implies_ignore_case():
    r = Replacer([("colour", "color")], word=True, preserve_case=True)
    assert r.sub("Colour and COLOUR, colourful") == ("Color and COLOR, colourful", 2)
