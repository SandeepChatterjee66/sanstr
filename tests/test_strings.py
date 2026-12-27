"""KMP / Horspool / builtin agree; banded edit distance = full DP; Myers diff is a minimal LCS script."""

import random

from sanstr import strings as S


def rand(rng, alpha="ab", n=30):
    return "".join(rng.choice(alpha) for _ in range(rng.randint(0, n)))


def test_prefix_function():
    assert S.prefix_function("abacaba") == [0, 0, 1, 0, 1, 2, 3]


def test_single_pattern_engines_agree():
    rng = random.Random(1)
    for _ in range(3000):
        p = rand(rng, "ab", 4) or "a"
        t = rand(rng, "abc", 60)
        ref = S.builtin_find_all(t, p)
        assert S.kmp_find_all(t, p) == ref
        assert S.horspool_find_all(t, p) == ref


def test_kmp_overlapping_and_streaming():
    assert S.kmp_find_all("aaaa", "aa", overlapping=True) == [0, 1, 2]
    m = S.KMPMatcher("abab")
    got = []
    for chunk in ["ab", "a", "bab", "", "ab"]:
        got += list(m.feed(chunk))
    assert got == S.kmp_find_all("abababab", "abab")


def full_osa(a, b):
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            c = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def test_edit_distance_matches_full_dp():
    rng = random.Random(2)
    for _ in range(2000):
        a, b = rand(rng, "abc", 8), rand(rng, "abc", 8)
        full = full_osa(a, b)
        assert S.edit_distance(a, b) == full
        for k in range(4):
            got = S.edit_distance(a, b, k)
            assert got == (full if full <= k else k + 1)


def test_suggest():
    assert S.suggest("uppr", ["upper", "lower", "title"])[0] == "upper"
    assert S.did_you_mean("nmae", ["name", "names"]).startswith("did you mean 'name'")
    assert S.suggest("zzzzzz", ["upper"]) == []


def lcs_len(a, b):
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return prev[-1]


def apply_script(a, b, ops):
    out = []
    for op, i, j in ops:
        if op == "=":
            assert a[i] == b[j]
            out.append(a[i])
        elif op == "+":
            out.append(b[j])
    return out


def test_myers_minimal_and_valid():
    rng = random.Random(3)
    for _ in range(1500):
        a, b = list(rand(rng, "abc", 15)), list(rand(rng, "abc", 15))
        ops = S.diff(a, b)
        assert apply_script(a, b, ops) == b
        assert [a[i] for op, i, _ in ops if op != "+"] == a
        assert len(S.lcs(a, b)) == lcs_len(a, b)


def test_unified_diff():
    a = ["a\n", "b\n", "c\n", "d\n"]
    b = ["a\n", "B\n", "c\n", "d\n", "e"]
    text = "".join(S.unified_diff(a, b, "x", "y"))
    assert "-b\n+B\n" in text
    assert "+e\n\\ No newline at end of file" in text
    assert text.startswith("--- x\n+++ y\n@@ -1,4 +1,5 @@")
    assert list(S.unified_diff(a, a)) == []
