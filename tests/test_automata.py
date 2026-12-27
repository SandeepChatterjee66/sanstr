"""Automata: char sets, globs (regex ≡ DFA ≡ NFA), minimisation, Aho–Corasick ≡ trie regex."""

import random
import re

import pytest

from sanstr.automata import AhoCorasick, CharSet, Glob, compare, trie_regex
from sanstr.automata import fa
from sanstr.automata.charset import Alphabet
from sanstr.automata.glob import expand_target, parse_target
from sanstr.errors import PatternError

ALPHA = "abcx./t0_"


def rand_str(rng, alphabet=ALPHA, n=6):
    return "".join(rng.choice(alphabet) for _ in range(rng.randint(0, n)))


class TestCharSet:
    def test_algebra(self):
        az = CharSet.range("a", "z")
        vowels = CharSet.of("aeiou")
        cons = az - vowels
        assert ord("b") in cons and ord("a") not in cons
        assert (cons | vowels) == az
        assert (~~az) == az
        assert (az & ~az).ranges == ()
        assert az.size() == 26

    def test_alphabet_partition(self):
        sets = [CharSet.range("a", "z"), CharSet.of("aeiou"), CharSet.of("/")]
        alpha = Alphabet(sets)
        # classes: vowels, consonants, '/', everything else
        assert len(alpha) == 4
        for s in sets:
            ids = alpha.classes_in(s)
            union = CharSet()
            for i in ids:
                union = union | alpha.classes[i]
            assert union == s
        assert alpha.classify(ord("e")) == alpha.classify(ord("o"))
        assert alpha.classify(ord("b")) != alpha.classify(ord("e"))


GLOBS = ["*.txt", "a?c", "**/x", "[!a-c]*", "{a,b*}c", "**", "*/*", "x[0-9]?", "*.{t,x}*", "a\\*b", "[]a]", "[a-"]


class TestGlob:
    @pytest.mark.parametrize("pattern", GLOBS)
    def test_regex_dfa_nfa_agree(self, pattern):
        rng = random.Random(hash(pattern) & 0xFFFF)
        g = Glob(pattern)
        d = g.dfa()
        n = fa.NFA.from_ast(g.ast())
        samples = [rand_str(rng) for _ in range(1500)] + ["a\\*b", "a*b", "]", "a", "[a-"]
        for s in samples:
            r = g.regex.match(s) is not None
            assert r == d.accepts(s) == n.accepts(s), (pattern, s)

    def test_captures(self):
        g = Glob("IMG_*.{jpg,png}")
        assert g.match("IMG_0042.jpg") == ("0042", "jpg")
        assert g.match("IMG_0042.gif") is None
        assert g.match("dir/IMG_1.jpg") is None  # '*' never crosses '/'

    def test_doublestar_dirs(self):
        g = Glob("src/**/*.py")
        assert g.match("src/a.py") is not None
        assert g.match("src/x/y/a.py") is not None
        assert g.match("src/x/y/a.pyc") is None

    def test_target(self):
        g = Glob("*_*.txt")
        pieces = parse_target("{2}-*.md", g.ncaptures)
        assert expand_target(pieces, "a_b.txt", g.match("a_b.txt")) == "b-a.md"
        with pytest.raises(PatternError):
            parse_target("{3}", g.ncaptures)

    def test_minimal_dfa_sizes(self):
        # *.txt over a compressed alphabet: minimal DFA has 5 live states (+ dead).
        d = Glob("*.txt").dfa()
        assert len(d) - len(d.dead_states()) == 5
        # Minimisation is idempotent.
        assert len(d.minimize()) == len(d)

    def test_compare(self):
        rel = compare(Glob("*.txt").ast(), Glob("report*").ast())
        assert rel["both"] and rel["both"].startswith("report") and rel["both"].endswith(".txt")
        assert compare(Glob("*.txt").ast(), Glob("*.md").ast())["both"] is None
        eq = compare(Glob("{a,b}").ast(), Glob("[ab]").ast())
        assert eq["only_first"] is None and eq["only_second"] is None

    def test_subset_blowup_guard(self):
        # (a|b)*a(a|b)^n needs 2^n states; a tiny budget must trip.
        a, b = fa.Sym(CharSet.of("a")), fa.Sym(CharSet.of("b"))
        ab = fa.Alt([a, b])
        node = fa.Cat([fa.Star(ab), a] + [ab] * 12)
        with pytest.raises(PatternError):
            fa.DFA.from_nfa(fa.NFA.from_ast(node), limit=500)


def naive_leftmost_longest(words, text):
    out, i = [], 0
    ws = sorted(set(words), key=len, reverse=True)
    while i < len(text):
        for w in ws:
            if text.startswith(w, i):
                out.append((i, i + len(w)))
                i += len(w)
                break
        else:
            i += 1
    return out


class TestMultiPattern:
    def test_differential(self):
        rng = random.Random(7)
        for _ in range(3000):
            words = list({rand_str(rng, "ab", 4) or "a" for _ in range(rng.randint(1, 7))})
            text = rand_str(rng, "abc", 40)
            ref = naive_leftmost_longest(words, text)
            ac = [(s, e) for s, e, _ in AhoCorasick(words).finditer(text)]
            rx = [m.span() for m in re.finditer(trie_regex(words), text)]
            assert ac == rx == ref, (words, text)

    def test_overlapping_occurrences(self):
        ac = AhoCorasick(["he", "she", "his", "hers"])
        found = sorted((end, ac.patterns[i]) for end, i in ac.iter_all("ushers"))
        assert found == [(4, "he"), (4, "she"), (6, "hers")]

    def test_trie_regex_shape(self):
        assert trie_regex(["foo", "foobar", "fox"]) == "fo(?:o(?:bar)?|x)"
        # pathological nesting falls back to a flat alternation
        words = ["a" * i for i in range(1, 400)]
        rx = re.compile(trie_regex(words))
        assert rx.match("a" * 500).end() == 399

    def test_special_chars(self):
        words = ["a.b", "a*", "[x]", "\\"]
        text = "a.b a* [x] \\ axb"
        assert [m.group(0) for m in re.finditer(trie_regex(words), text)] == ["a.b", "a*", "[x]", "\\"]
