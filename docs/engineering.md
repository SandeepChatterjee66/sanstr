# Engineering: how sanstr is made fast and reliable

[Foundations](theory.md) explains *what* each engine computes. This page explains how the implementation stays fast in pure Python, what it guarantees, and how those guarantees are tested.

## Performance principles

CPython runs roughly 30–100 ns per bytecode-level operation, while its C-implemented primitives (`str.find`, `bytes.replace`, `re`) process hundreds of megabytes per second. Nearly every speed decision in sanstr comes from this asymmetry. Per-character work goes to C, and Python does only the per-token, per-match or per-file work.

| Where | Technique | Effect |
|---|---|---|
| Lexer | One compiled search for the four bytes that can start a token, `\\`, `{{`, `}}`, `$$`; prose between them is never iterated in Python | ~190 MB/s on prose |
| Lexer | One combined regex (a single DFA pass) for the common `$$name(.ident)*` shape | fewer regex probes per reference |
| Parser | Syntax-directed translation straight into executable nodes; filters, arguments and regexes resolved at compile time | no per-render lookups |
| Renderer | Output pieces appended to one list and joined once | O(output), never quadratic concatenation |
| Renderer | Scopes are linked dictionaries, so creating one per loop item is O(1); built-ins are created once per render | 0.67 M items/s |
| Single literal | `bytes.replace` on raw file bytes, with no decode/encode (correct because UTF-8 is self-synchronising) | ~1.2 GB/s |
| Many literals | Trie-compiled regex runs in C, one branch per character | 29× faster than flat alternation |
| Huge files | Bounded-lookahead streaming for literal rules (1 MiB chunks) | constant memory |
| Unchanged files | `bytes.count` before replacing; files with no match are never rewritten | mtimes preserved, no write I/O |
| Many files | `--jobs N` process pool with deterministic result order | 2.75× at 8 workers on regex work |
| Compilation | `compile_template` and `compile_glob` are LRU-cached | repeat calls cost a dict lookup |

## Measured results

From `python benchmarks/bench.py` on an Apple-silicon laptop with Python 3.14. The script loads the 1.x implementation from git history, so old and new run on the same machine.

```
== template rendering ==
     1000 items  new      1.52 ms   ( 0.66 M items/s)
    10000 items  new     14.86 ms   ( 0.67 M items/s)
   100000 items  new    148.60 ms   ( 0.67 M items/s)
  v1.0 vs v2.0, 2000 list items, identical output:    180.89 ms vs      2.95 ms  → 61× faster
    (v1.0 rebuilt a processor and copied all 113 environment variables per item)

== lexer throughput ==
  2.8 MB template      14.67 ms   ( 193.1 MB/s, mostly plain text skipped in C)
  dense markup (1.0 MB, 400000 tokens)     294.82 ms   (1.36 M tokens/s)

== single-pattern search (5 MB text) ==
  builtin (Two-Way/Horspool, C)         4.25 ms   ( 1176.4 MB/s)
  Horspool (Python)                    72.80 ms   (   68.7 MB/s)
  KMP (Python)                        157.87 ms   (   31.7 MB/s)
  bytes.replace (sanstr default)        4.20 ms   ( 1191.7 MB/s)

== multi-pattern replacement (2 MB text) ==
  1990 patterns
  trie regex (sanstr default)        101.45 ms
  flat alternation regex               2.97 s    ( 29.3× slower)
  Aho–Corasick (pure Python)         236.72 ms   (  2.3× slower, streaming-capable)
  k× str.replace (WRONG semantics)      2.97 s    (sequential: outputs get re-scanned)

== directory replace (400 files × 50 KB) ==
  jobs=1      91.80 ms   ( 217.9 MB/s, bytes fast path)
  jobs=4     167.80 ms
```

How to read these numbers:

- The 61× rendering speed-up is measured on list input, the only case where 1.x produced correct output. For newline-separated strings, 1.x did not iterate at all, so there is nothing meaningful to compare.
- KMP and Horspool are slower than the built-in search, because they are pure Python and the built-in is C. They are kept as independent oracles for testing and because KMP is strictly online. The default engine is chosen by measurement, not by asymptotics.
- `--jobs` hurts I/O-bound work. On the byte fast path, process start-up takes longer than the parallel work saves (92 ms at `jobs=1` vs 168 ms at `jobs=4`). It helps CPU-bound rules: a regex rule over 200 files of 200 KB took 1.43 s at `jobs=1`, 0.61 s at `jobs=4` and 0.52 s at `jobs=8`. The default is therefore 1. Use `-j 0` (all CPUs) for regex or large rule sets over big trees.

## Engine selection

`Replacer(engine="auto")` picks the fastest engine that is correct for the rules:

```
--regex                     → Python re (several rules → one alternation, rule order breaks ties)
1 literal, no flags         → bytes.replace on raw bytes            (C fastsearch)
k literals or -I/-w/-p      → trie-compiled regex                   (C re)
--engine aho|kmp|horspool   → pure-Python automata                  (oracles, streaming)
```

Run `sanstr replace … -v` to print the plan that was chosen.

## Reliability guarantees

| Guarantee | Mechanism |
|---|---|
| **No torn writes.** A reader sees the old file or the new one, never half of each, even if sanstr is killed | write to a temporary file in the same directory, then `os.replace` (atomic on POSIX and Windows) |
| **Permissions preserved** | `shutil.copymode` from the original before the swap |
| **Byte-exact round trips** | decode with `surrogateescape`, so invalid UTF-8 bytes survive decode → edit → encode unchanged; tested with Latin-1 input |
| **Binary files never edited** | a NUL byte in the first 8 KiB marks a file binary (the heuristic git and grep use); such files are copied verbatim in mirror mode |
| **Untouched files untouched** | files with zero matches are not rewritten, so their mtimes do not change (tested) |
| **Deterministic output** | directory walks are sorted, declaration directories load in sorted order, process-pool results come back in input order |
| **No accidental recursion** | an output directory inside the input is excluded from the walk; VCS directories (`.git`, `.hg`, `.svn`, …) are skipped; symlinked directories are not followed |
| **Renames cannot lose data** | plans are validated (injective, no clobbering, case-insensitive-aware) before any change; in-place execution is sequenced, uses one temporary per cycle, and rolls back on failure |
| **Output names cannot escape** | multi-file output names and rename targets must be relative paths without `..` |
| **Templates cannot run code** | conditions are parsed by a closed grammar and evaluated by a total interpreter; there is no `eval` |
| **Saved-template names cannot traverse** | names must match `[A-Za-z0-9][A-Za-z0-9._-]*` |
| **Read-only commands have no side effects** | configuration directories are created only when a template is saved; 1.x created them on every start |
| **Resource limits** | ranges capped at 5 M items (and lazy for integers); DFA construction capped at 20,000 states; Z3 queries time out after 5 s |

## Diagnostics

Every user-input error carries a source, line, column, the offending line with a caret, and usually a hint:

```
sanstr: error: people.txt:2:1: expected 'name = value'
    bad line here
    ^
  hint: declarations look like: name = value

sanstr: error: <inline>:1:1: cannot iterate ns, es together: ns has 2, es has 1 items
    {{ $$n $$e }}
    ^
  hint: lists used in one block are walked in lockstep and must be equally long; nest blocks to combine every pair instead
```

Unknown names get edit-distance suggestions (banded DP, [theory §10](theory.md#10-approximate-matching)) everywhere a name can be mistyped: variables, filters, saved templates. Undefined variables render as their own source text, e.g. `$$nmae`, so mistakes stay visible, and a warning lists them. `--strict` turns them into errors.

Exit codes: `0` success, `1` error (or findings for `check`, or a proven collision for `explain rename`), `2` usage error, `130` interrupted.

## Testing strategy

There are 175 tests. Most important properties are checked by differential testing: two independent implementations of the same specification must agree on thousands of random inputs. That kind of test catches bugs that example-based tests miss.

| Property | Implementations compared | Cases |
|---|---|---|
| Glob semantics | Python regex ≡ Thompson NFA simulation ≡ minimal DFA | 12 patterns × 1,500 strings |
| Multi-pattern matching | Aho–Corasick ≡ trie regex ≡ naive leftmost-longest | 3,000 random sets |
| Single-pattern search | `str.find` ≡ KMP ≡ Horspool | 3,000 |
| All replace engines | builtin ≡ kmp ≡ horspool ≡ trie ≡ aho | 500 per engine, 800 multi-rule |
| Streaming | chunked output ≡ whole-text output, random split points | 1,200 |
| Edit distance | banded DP ≡ full DP table, for every bound k | 2,000 pairs |
| Diff | Myers script applies correctly, LCS length ≡ quadratic DP | 1,500 |
| SAT solver | DPLL ≡ brute-force truth table | 600 formulas |
| Escaping | `unescape(escape(s)) == s` and `render(escape(s)) == s` | 5,000 strings |
| Rename sequencing | simulated filesystem: no overwrite, every file reaches its target | 500 random maps |
| Rename collisions | each Z3 witness re-checked against the real matcher | per test |

Every random test but one uses a fixed integer seed, so failures are reproducible. The glob DFA/NFA test (`tests/test_automata.py:53`) seeds with `hash(pattern)`, which changes between runs unless `PYTHONHASHSEED` is set. The suite runs in about 3 seconds. Tests that need Z3 are skipped when it is not installed.

Writing these tests found real bugs during development. Two examples: an unterminated `[` or `{` sent the glob parser into an infinite loop, and `**/*` swallowed the `*` that followed it.

## Layering and reuse

```
              ┌──────────── cli.py ─────────────┐
              │ render replace rename check …   │
              └──┬─────────┬──────────┬─────────┘
   template/ ────┘   engines/         analysis/
   lexer → parser    replace, batch   logic (DPLL)
   → nodes, expr     rename           checks (Z3)
         │              │                 │
         └──── automata/ ─── strings.py ──┘
              charset, fa, glob, aho     kmp, horspool, edit distance, myers
```

Lower layers never import upper ones. Several features share the same engines:

- Glob compiler: `rename`, `--include`/`--exclude`, `explain glob`, and the Z3 injectivity encoding.
- Rule parser `split_rule`: the CLI, rules files, and the `replace[old->new]` and `resub[...]` filters.
- Reference scanner: the template body and condition expressions.
- Aho–Corasick: replacement and the rule-interaction analysis.
- Range parser: declarations and `FOR i IN 1...10`.
- Edit distance: every "did you mean" hint.
- Myers diff: `--diff`, `sanstr diff`, and `strings.lcs`.
