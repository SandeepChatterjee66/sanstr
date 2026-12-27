# Changelog

## 2.0.0 (2026-12-25)

A rewrite. The single `sanstr.py` script is now the `sanstr` package. It has a stable API, separate reusable engines, subcommands and 170+ tests. The 1.x command forms still work (see [Compatibility](#compatibility)).

### Fixed

In 1.x, 13 of its own 27 tests failed. Every 1.x bug below is fixed and covered by a test:

- **Arbitrary code execution.** `{{ IF … }}` conditions were passed to Python's `eval`, so a template or a declaration value could run any code. Conditions now go through a dedicated parser and evaluator. Nothing is ever evaluated as Python.
- **The documented commands crashed.** `sanstr file.tmpl --declaration=vars.txt` and `sanstr 'old->new' --input=… --output=…`, the examples in the 1.x README, both failed with argument errors.
- **`IF` / `ELSE` was broken.** The `ELSE` branch was ignored or rendered together with the `IF` branch. Nested conditions did not parse.
- **Iteration was broken.** Multi-line declaration blocks were not iterated, so `{{ … $$name … }}` printed the whole block once.
- **Filters were broken.** `.len`, chained filters and pipes either failed or returned the wrong value.
- **Escaping did not round-trip.** Escaped text did not render back to the original.
- **Ranges.** Zero-padded ranges (`01...12`) lost their padding. Simple variables and multi-line strings were mis-parsed in several cases.
- **Replace and rename.**
  - Two files could be renamed onto the same name, and one was silently overwritten.
  - Only a single `*` was supported, and renaming in place was not possible.
  - Writes were not atomic, so a crash could truncate a file.
  - Directory runs descended into `.git` and aborted at the first binary or non-UTF-8 file.
- **Side effects at startup.** Every invocation created `~/.sanstr/` and `~/.sanstrrc`. Now nothing is created until you save a template.

### Changed (clarified semantics)

- **Separators.** The join suffix after `}}` is one of `\n` (default), `\t`, `\s`, `\0`, `\f`, or `[[any text]]`. `\f` splits the output into separate documents for `-o DIR --filename …`.
- **Arithmetic.** `+N`, `-N` and `+$$var` are arithmetic when both sides are numbers or dates, and literal text otherwise. **`-$$var` is never subtraction**, so `$$app-$$env` prints `web-prod`, as people writing names expect. Write `$${v}-5` to put a literal `-5` after a number.
- **Undefined variables.** By default they are left in the output as written, with a warning and a did-you-mean hint. `--strict` makes them errors.
- **Multiple rules, applied simultaneously.** 1.x accepted one rule per run. Now any number of rules are applied in one pass. A replacement is never re-scanned, so `a->b b->a` swaps the two, and the longest match wins at each position.
- **Environment variables** are read as `$$ENV.HOME`. 1.x injected every environment variable as a top-level variable, where it could shadow your own.
- **`-p/--preserve-case`** implies case-insensitive matching, so `Foo`, `FOO` and `foo` are all found.
- **Commands.** The tool now uses subcommands (`render`, `replace`, `rename`, …) instead of one command with `--mode`.

### Added

- **Template language.**
  - Parsed by a regular lexer and an LL(1) pushdown parser.
  - Explicit `FOR … IN … SEP`, `SET`, `INCLUDE` (with cycle detection), `{{# comments #}}` and `ELIF`.
  - Conditions support `and`, `or`, `not`, `in`, `startswith`, `endswith`, `contains`, `matches` and ranges.
  - Mappings, read with `$$a.b`, and JSON declarations.
  - Lockstep iteration over several lists, and `$$loop` metadata.
  - Standalone-tag line trimming.
  - About 65 filters, including case conversions that split `parseHTTPResponse` correctly.
  - Date arithmetic.
  - Built-ins `NOW`, `YEAR` and `PWD`, alongside `TODAY`.
  - Multi-file output.
- **Errors** give `file:line:col`, the offending line with a caret, and a hint.
- **Replace.**
  - Whole-word, case-insensitive and case-preserving modes.
  - Rules files, `--include` and `--exclude`, `--diff`, `--backup`, `--only-changed`.
  - `--jobs` for parallel processing.
  - Streaming for large files.
  - Selectable engines: builtin, trie, regex, Aho–Corasick, KMP, Horspool.
- **Rename.**
  - Full glob syntax with captures (`*`, `?`, `**`, `[..]`, `{a,b}`) and `{N}` references.
  - Up-front plan validation for injectivity, clobbering and case-insensitive filesystems.
  - Safe in-place cycles, with rollback on failure.
  - `--prove` uses SMT to check injectivity for every possible name.
- **New commands.**
  - `check`: syntax errors, undefined variables, and dead `IF` branches found with SAT/SMT.
  - `explain`: shows the DFA, Aho–Corasick automaton, parse tree, glob comparison, and Graphviz output.
  - `vars`, `filters`, `diff` (Myers), and `escape` / `unescape`.
- **Template store.** `template show` and `template path`, `--from FILE`, `$SANSTR_HOME` and `$SANSTRRC`.
- **Python API.**
  - `Template`, `render`, `Replacer`, `Glob`, `escape`, declarations, `register_filter`.
  - Reusable layers: `sanstr.automata`, `sanstr.strings`, `sanstr.analysis`.
- **Packaging.** `pyproject.toml`, `python -m sanstr`, and an optional `[solver]` extra for Z3.

### Performance

Rendering list input is about 61× faster than 1.x, with identical output. For the other numbers see [docs/engineering.md](docs/engineering.md):
- prose lexes at about 190 MB/s;
- a single literal replace runs at about 1.2 GB/s;
- 2,000 literal rules run in one pass, 29× faster than a flat alternation.

### Compatibility

| 1.x | 2.0 equivalent |
|---|---|
| `sanstr file.tmpl --declaration=vars.txt [--output=f]` | `sanstr render file.tmpl -d vars.txt [-o f]` |
| `sanstr process …` | `sanstr render …` |
| `sanstr 'a->b' --input=x --output=y [--mode=content]` | `sanstr replace 'a->b' -i x -o y` |
| `sanstr 'a->b' --input=x --output=y --mode=filename` | `sanstr rename 'a->b' -i x -o y` |

The old forms are translated automatically.

## 1.x

The original single-file script.
