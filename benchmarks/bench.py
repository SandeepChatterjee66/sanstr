#!/usr/bin/env python3
"""Reproducible micro-benchmarks for sanstr.

    python benchmarks/bench.py            # all
    python benchmarks/bench.py replace    # one group

The 1.x implementation is loaded from git history (commit 16ca71d) when the
repository is available, so old and new are measured on the same machine.
"""

from __future__ import annotations

import importlib.util
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sanstr import Replacer, Template  # noqa: E402
from sanstr.automata.aho import AhoCorasick, trie_regex  # noqa: E402
from sanstr.strings import builtin_find_all, horspool_find_all, kmp_find_all  # noqa: E402
from sanstr.template.lexer import tokenize  # noqa: E402

OLD_COMMIT = "16ca71d"


def best(fn, repeat=5, number=1):
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        for _ in range(number):
            fn()
        times.append((time.perf_counter() - t0) / number)
    return min(times)


def fmt(sec):
    return f"{sec * 1e3:9.2f} ms" if sec < 1 else f"{sec:9.2f} s "


def load_old():
    try:
        src = subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_COMMIT}:sanstr.py"],
                             capture_output=True, text=True, check=True).stdout
    except Exception:
        return None
    d = tempfile.mkdtemp()
    os.environ.setdefault("HOME", d)
    path = Path(d) / "sanstr_v1.py"
    path.write_text(src)
    spec = importlib.util.spec_from_file_location("sanstr_v1", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def bench_render():
    print("\n== template rendering ==")
    for n in (1_000, 10_000, 100_000):
        names = "\n".join(f"user{i}" for i in range(n))
        t = Template("{{ Hello $$name, welcome to $$team! }}")
        new = best(lambda: t.render(names=names, team="R&D"), repeat=3)
        print(f"  {n:>7} items  new {fmt(new)}   ({n / new / 1e6:5.2f} M items/s)")
    old = load_old()
    if old is not None:
        n = 2_000
        names = [f"user{i}" for i in range(n)]  # v1.0 only iterates real lists correctly
        tpl = "{{ Hello $$name, welcome to $$team! }}"
        o_out = old.TemplateProcessor({"names": names, "team": "R&D"}).process_template(tpl)
        t = Template(tpl)
        assert o_out == t.render(names=names, team="R&D"), "v1 and v2 disagree"
        o = best(lambda: old.TemplateProcessor({"names": names, "team": "R&D"}).process_template(tpl), repeat=3)
        nw = best(lambda: t.render(names=names, team="R&D"), repeat=3)
        print(f"  v1.0 vs v2.0, {n} list items, identical output: {fmt(o)} vs {fmt(nw)}  → {o / nw:,.0f}× faster")
        print(f"    (v1.0 rebuilt a processor and copied all {len(os.environ)} environment variables per item)")


def bench_lexer():
    print("\n== lexer throughput ==")
    para = ("Plain prose with no markup at all, repeated to make a large template. " * 20 + "\n")
    text = para * 2000 + "{{ $$a.upper }}\n" * 2000
    mb = len(text) / 1e6
    s = best(lambda: tokenize(text), repeat=3)
    print(f"  {mb:.1f} MB template  {fmt(s)}   ({mb / s:6.1f} MB/s, mostly plain text skipped in C)")
    dense = "$$a.upper {{ $$b }} " * 50000
    s = best(lambda: tokenize(dense), repeat=3)
    ntok = len(tokenize(dense))
    print(f"  dense markup ({len(dense) / 1e6:.1f} MB, {ntok} tokens)  {fmt(s)}   ({ntok / s / 1e6:4.2f} M tokens/s)")


def bench_single():
    print("\n== single-pattern search (5 MB text) ==")
    rng = random.Random(1)
    text = "".join(rng.choice("abcdefghij ") for _ in range(5_000_000))
    pat = "abcdefg"
    for name, fn in (("builtin (Two-Way/Horspool, C)", builtin_find_all), ("Horspool (Python)", horspool_find_all),
                     ("KMP (Python)", kmp_find_all)):
        s = best(lambda: fn(text, pat), repeat=3 if name.startswith("builtin") else 1)
        print(f"  {name:<32} {fmt(s)}   ({len(text) / s / 1e6:7.1f} MB/s)")
    data = text.encode()
    s = best(lambda: data.replace(b"abcdefg", b"X"), repeat=3)
    print(f"  {'bytes.replace (sanstr default)':<32} {fmt(s)}   ({len(data) / s / 1e6:7.1f} MB/s)")


def bench_multi():
    print("\n== multi-pattern replacement (2 MB text) ==")
    rng = random.Random(2)
    words = sorted({"".join(rng.choice("abcdefghijklmnop") for _ in range(rng.randint(3, 8))) for _ in range(2000)})
    text = " ".join(rng.choice(words) if rng.random() < 0.3 else
                    "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(6)) for _ in range(300_000))[:2_000_000]
    table = {w: w.upper() for w in words}
    trie = re.compile(trie_regex(words))
    flat = re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)))
    s_trie = best(lambda: trie.sub(lambda m: table[m.group(0)], text), repeat=3)
    s_flat = best(lambda: flat.sub(lambda m: table[m.group(0)], text), repeat=1)
    ac = AhoCorasick(words)
    s_ac = best(lambda: ac.replace(text, [table[w] for w in words]), repeat=1)

    def sequential():
        t = text
        for w in words:
            t = t.replace(w, table[w])
        return t
    s_seq = best(sequential, repeat=1)
    print(f"  {len(words)} patterns")
    print(f"  trie regex (sanstr default)     {fmt(s_trie)}")
    print(f"  flat alternation regex          {fmt(s_flat)}   ({s_flat / s_trie:5.1f}× slower)")
    print(f"  Aho–Corasick (pure Python)      {fmt(s_ac)}   ({s_ac / s_trie:5.1f}× slower, streaming-capable)")
    print(f"  k× str.replace (WRONG semantics) {fmt(s_seq)}   (sequential: outputs get re-scanned)")
    assert trie.sub(lambda m: table[m.group(0)], text) == ac.replace(text, [table[w] for w in words])[0]


def bench_files():
    print("\n== directory replace (400 files × 50 KB) ==")
    d = Path(tempfile.mkdtemp())
    rng = random.Random(3)
    for i in range(400):
        body = "".join(rng.choice("abcdefgh \n") for _ in range(50_000))
        (d / f"f{i:03}.txt").write_text(body + " needle ")
    from sanstr.engines.batch import replace_paths
    rep = Replacer([("needle", "thread")])
    s1 = best(lambda: replace_paths(rep, d, None, in_place=True, dry_run=True), repeat=3)
    print(f"  jobs=1  {fmt(s1)}   ({400 * 50_000 / s1 / 1e6:6.1f} MB/s, bytes fast path)")
    s4 = best(lambda: replace_paths(rep, d, None, in_place=True, dry_run=True, jobs=4), repeat=3)
    print(f"  jobs=4  {fmt(s4)}")


GROUPS = {"render": bench_render, "lexer": bench_lexer, "single": bench_single, "multi": bench_multi,
          "files": bench_files}

if __name__ == "__main__":
    print(f"Python {sys.version.split()[0]} on {sys.platform}")
    for name in sys.argv[1:] or GROUPS:
        GROUPS[name]()
