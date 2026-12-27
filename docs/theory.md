# Foundations: sanstr as applied automata theory

Every feature of sanstr is a classical problem from formal-language theory. Each one is solved by the weakest machine that can solve it, because weaker machines are faster, easier to analyse, and come with stronger guarantees.

This document states each problem formally, names the automaton or algorithm that solves it, gives its complexity, and points to the code. It assumes you know what a regular expression is. Everything else is introduced as it comes up.

- [1. The map: Chomsky hierarchy → sanstr](#1-the-map)
- [2. Declarations: a regular language](#2-declarations-a-regular-language)
- [3. Templates: a regular lexer under a context-free parser](#3-templates-a-regular-lexer-under-a-context-free-parser)
- [4. Conditions: an operator-precedence grammar](#4-conditions-an-operator-precedence-grammar)
- [5. Globs: from pattern to minimal DFA](#5-globs-from-pattern-to-minimal-dfa)
- [6. Multi-pattern replacement: Aho–Corasick and transducers](#6-multi-pattern-replacement)
- [7. Single-pattern search: KMP, Horspool, Two-Way](#7-single-pattern-search)
- [8. Escaping: a pair of inverse transducers](#8-escaping-a-pair-of-inverse-transducers)
- [9. Case conversion: a Mealy machine](#9-case-conversion-a-mealy-machine)
- [10. Approximate matching: edit distance by dynamic programming](#10-approximate-matching)
- [11. Diff: longest common subsequence via Myers' algorithm](#11-diff-lcs-via-myers)
- [12. Rename plans: injective functions and parallel moves](#12-rename-plans)
- [13. Static analysis: SAT and SMT](#13-static-analysis-sat-and-smt)
- [14. Summary of complexities](#14-summary)

---

## 1. The map

The Chomsky hierarchy classifies languages by the machine needed to recognise them:

| Type | Language class | Recogniser | Memory |
|---|---|---|---|
| 3 | regular | finite automaton (DFA/NFA) | finite state only |
| 2 | context-free | pushdown automaton (PDA) | a stack |
| 1 | context-sensitive | linear-bounded automaton | tape ∝ input |
| 0 | recursively enumerable | Turing machine | unbounded |

sanstr uses types 3 and 2 only. Each component sits at the lowest level that can express it:

| Component | Language | Machine in sanstr | Time | Code |
|---|---|---|---|---|
| Declaration files | regular | 2-state line machine + one DFA per line | O(n) | [declarations.py](../sanstr/declarations.py) |
| Template tokens | regular | skip-scan + anchored DFAs | O(n) | [template/lexer.py](../sanstr/template/lexer.py) |
| Template structure | context-free, LL(1) | deterministic PDA, explicit stack | O(tokens) | [template/parser.py](../sanstr/template/parser.py) |
| Conditions | context-free, LL(1) | Pratt (precedence-climbing) parser | O(tokens) | [template/expr.py](../sanstr/template/expr.py) |
| Globs | regular | Thompson NFA → DFA → Hopcroft-minimal DFA | O(n) match | [automata/](../sanstr/automata/) |
| k-pattern search | regular: Σ\*(p₁\|…\|p_k) | Aho–Corasick DFA / trie regex | O(n + z) | [automata/aho.py](../sanstr/automata/aho.py) |
| 1-pattern search | regular: Σ\*p | KMP DFA, Horspool, Two-Way | O(n) | [strings.py](../sanstr/strings.py) |
| Replacement | rational function | subsequential transducer, delay L−1 | O(n) | [engines/replace.py](../sanstr/engines/replace.py) |
| Escaping | rational bijection onto its image | two transducers, lookahead ≤ 2 | O(n) | [escape.py](../sanstr/escape.py) |
| Case conversion | rational function | Mealy machine, 4 states | O(n) | [text.py](../sanstr/text.py) |

Two problems are not about recognising a language, and use other classical tools:

- Edit distance and diff use dynamic programming over the edit graph (§10, §11).
- "Can this branch ever run?" and "can this rename collide?" are satisfiability problems, handed to a SAT solver or to Z3 (§13).

---

## 2. Declarations: a regular language

A declaration file is a sequence of lines, each a comment, a blank, or an assignment:

```
file    ::= line*
line    ::= blank | comment | name "=" value | name "=" BLOCK-OPEN body* BLOCK-CLOSE
value   ::= dq-string | sq-string | triple | list | range | number | bool | bare
list    ::= "[" item ("," item)* "]"        -- items are scalars, no nesting
range   ::= atom "..." atom ("step" int)?
```

**Claim.** This language is regular. Nothing nests: lists contain only scalars, and a multi-line block cannot contain another block. A regular language needs no stack, so a finite automaton suffices.

**Machine.** The parser is a two-state machine over *lines*:

```
           line is   name = '''           closing '''
 ┌────────┐ ───────────────────────────▶ ┌───────┐
 │ NORMAL │                              │ BLOCK │ ⟲ any other line: append to body
 └────────┘ ◀─────────────────────────── └───────┘
     ⟲ assignment/comment/blank: classify with one anchored regex
```

In state NORMAL every line is classified by a single anchored regular expression, which runs as one left-to-right pass. The parser never looks back across lines and never recurses. It runs in O(total length) and reports errors at the first offending line and column.

Ranges are handled by a small *generator* instead of a recogniser. `1...4000000` is stored as a Python `range`, which takes O(1) memory, and only padded or date ranges are materialised. A 5 M-item cap guards against accidental exhaustion.

---

## 3. Templates: a regular lexer under a context-free parser

### 3.1 Why one machine is not enough

Blocks nest:

```
{{ $$x {{ $$y }} }}
```

**Theorem.** The set of balanced `{{ … }}` strings is not regular.

*Proof (pumping lemma).* Suppose a DFA with p states recognised the language. Take w = `{`^2p `}`^2p, which is p nested empty blocks. Within its first p characters the DFA must revisit a state. Those characters are all `{`, so the part between the two visits can be repeated. Repeating it adds `{` characters without adding `}` characters, and the DFA still accepts. The result is unbalanced, a contradiction. ∎

So structure needs a stack (type 2). The *tokens*, though, are regular, and recognising them with a finite automaton is much cheaper than running a general parser over raw characters. This is the classical lexer/parser split.

### 3.2 The lexer (type 3)

| Token | Regular expression (simplified) |
|---|---|
| TEXT | `([^\\{}$] \| \{(?!\{) \| \}(?!\}) \| \$(?!\$))+` |
| ESCAPE | `\\(\\ \| {{ \| }} \| \$\$ \| \[\[ \| ]] \| -> \| \|)` |
| VAR | `\$\$` ident (`.` ident `[`arg`]`?)\* (`\|` filter)\* (`[+-]` operand)\* or `\$\${…}` |
| OPEN | `{{` not followed by a keyword |
| CLOSE | `}}` (`\\[ntfs0]` \| `\[\[` sep `]]`)? |
| TAG | `{{` ws\* KEYWORD … `}}` |

**Skip-scanning.** TEXT is the token that matters for speed, since templates are mostly prose. The lexer does not step through TEXT one character at a time. It asks one compiled regex for the next position where *any* other token could start: `\\|\{\{|\}\}|\$\$`. The C regex engine finds it with a first-character scan, so plain text costs about as much as `str.find`. This is the same idea as `memchr`-driven fast paths in production lexers. It runs at about 190 MB/s on prose ([engineering.md](engineering.md)).

**Single-DFA fast path for references.** Most references have the shape `$$name(.ident)*`. One regex with a negative lookahead recognises the whole token in a single DFA pass. The general scanner, which handles `[args]`, `| pipes` and `+n` arithmetic, runs only when that lookahead fails.

**Maximal munch with a semantic tie-break.** In `$$name.txt`, the lexer reads the whole dotted chain greedily. At render time a segment acts as a mapping key if the value has one, as a filter if one by that name exists, and otherwise prints as literal text. A sentence ending in `$$name.` therefore keeps its full stop, and `$$file.txt` prints `alice.txt`.

**Standalone-line rule.** When a tag such as `{{ IF … }}` is alone on its line, the whole line disappears, newline included. This is a rewrite over the token stream with one token of context on each side, a finite-lookahead transduction. It keeps control structure from leaving blank lines in the output.

### 3.3 The parser (type 2)

```
template ::= item*
item     ::= TEXT | VAR
           | OPEN item* CLOSE
           | IF item* (ELIF item*)* (ELSE item*)? ENDIF
           | FOR item* ENDFOR
           | SET | INCLUDE | COMMENT
```

Every production is chosen by the *current* token alone, so the grammar is LL(1). An LL(1) grammar can be parsed by a deterministic pushdown automaton. sanstr's parser is that automaton, written out directly:

- **Stack alphabet:** frames `root | block | if | for`, each holding its partial children.
- **Push** on OPEN, IF and FOR. **Pop** on CLOSE, ENDIF and ENDFOR. ELIF and ELSE change the top frame without pushing.
- **Accept** when input ends with only `root` on the stack.

The stack is an explicit list and not the Python call stack, so nesting depth is bounded by memory and not by the interpreter's recursion limit. The stack also gives precise errors. When input ends early, the top frame records where the unclosed construct *opened*:

```
t.tmpl:3:1: IF opened here is never closed
  hint: add {{ ENDIF }}
```

**Syntax-directed translation.** The parser builds executable node objects directly, with no separate AST-to-code pass. Work that can be done at compile time is done there: filter lookup, filter arguments, regex compilation, loop-variable binding, and each block's plural candidates (`name → names, namees, …`).

### 3.4 Implicit iteration, formally

For a block B, let R(B) be the variables B refers to directly, excluding variables bound inside it by FOR or SET and excluding nested blocks. At render time with scope σ:

```
pairs(B, σ) = { (x, P) | x ∈ R(B), x ∉ dom σ, P = first plural of x with P ∈ dom σ }
```

If `pairs` is empty, B renders once. Otherwise every listed plural is turned into a sequence and they are walked in lockstep, as a zip. Their lengths must be equal, which is checked with an error that names each list's length. Nesting blocks gives the Cartesian product instead. This keeps both "parallel lists" and "all combinations" expressible without new syntax.

---

## 4. Conditions: an operator-precedence grammar

```
expr ::= or
or   ::= and ("or" and)*
and  ::= not ("and" not)*
not  ::= "not" not | cmp
cmp  ::= operand (OP operand)?        OP ∈ { == != < <= > >= in "not in" contains startswith endswith matches }
```

This is the textbook precedence grammar. sanstr parses it with Pratt parsing (precedence climbing): one token of lookahead, one function per precedence level, linear time.

The result is a closed tree of node types, evaluated by a total interpreter with explicit coercions (`to_number`, `to_text`, `as_bool`). Version 1.x passed conditions to Python's `eval`, which let any template run arbitrary code. That path no longer exists: `{{ IF __import__("os").system("…") }}` is now rejected as a syntax error, because a bare name, a call or an attribute access is not part of the grammar.

Operands that are `$$references` are scanned by the *same* routine as the template body, so filters and arithmetic behave identically everywhere.

---

## 5. Globs: from pattern to minimal DFA

### 5.1 The language

| Glob | Regular expression over Σ (code points) |
|---|---|
| `*` | (Σ ∖ {/})\* |
| `?` | Σ ∖ {/} |
| `**` | Σ\* |
| `**/` | ε \| Σ\*/ |
| `[a-z]`, `[!a-z]` | a class, minus `/` |
| `{a,b}` | a \| b, recursively |

### 5.2 Alphabet compression

A DFA over 1,114,112 code points is impractical. sanstr labels edges with character sets, stored as sorted interval lists, and before determinising it partitions Σ into equivalence classes ("minterms"). Two characters are in the same class iff every edge set contains both or neither. For `*.{jpg,png}` that gives 7 classes, so the DFA table is 7 columns wide instead of a million. Finding a character's class is a binary search over interval endpoints. RE2, Rust's `regex` and flex use the same idea. ([charset.py](../sanstr/automata/charset.py))

### 5.3 Thompson → Rabin–Scott → Hopcroft

1. **Thompson's construction** builds an ε-NFA with at most 2·|pattern| states, one small gadget per operator.
2. **Subset construction** (Rabin–Scott) builds the DFA whose states are ε-closed sets of NFA states. The worst case is exponential: (a|b)\*a(a|b)^(n−1) needs 2ⁿ states. A state budget turns that blow-up into a clear error instead of a hang, and a test checks the budget.
3. **Hopcroft's algorithm** minimises in O(k·n log n) by refining the partition {accepting, rejecting}. It always splits off the smaller half, which gives the log factor.
4. States are then numbered in BFS order from the start state.

By the Myhill–Nerode theorem, the minimal DFA is unique up to renaming states, and BFS numbering fixes the naming. So `sanstr explain glob` prints *the* canonical automaton for a pattern: two equivalent globs print identical tables.

```console
$ sanstr explain glob '*.{jpg,png}'
minimal DFA: 7 states, 7 character classes
→  q0: [^./] → q0; . → q1
   q1: [^./jp] → q0; . → q1; j → q3; p → q4
   …
 * q6: [^./] → q0; . → q1
```

### 5.4 Questions answered with products

Given minimal DFAs A and B over a shared alphabet, a breadth-first search over the product automaton A×B finds the *shortest* string that is

- in both (overlap),
- in A but not B (A ⊄ B),
- in B but not A (B ⊄ A).

If the last two searches find nothing, the patterns are equivalent. This is how `explain glob --vs` reports overlap with examples, and it is a complete decision procedure: regular-language inclusion is decidable.

### 5.5 Why execution still uses `re`

A DFA can say *whether* a name matches, but not *which characters each `*` consumed*. Captures need tagged automata or backtracking. sanstr therefore compiles each glob twice: to a Python regex with capture groups, which runs in C and supplies the captures, and to the automaton, used for analysis. A differential test checks on thousands of random strings that the regex, the NFA simulation and the minimal DFA accept exactly the same strings.

---

## 6. Multi-pattern replacement

### 6.1 Specification

Given rules {p₁→r₁, …, p_k→r_k}, scan the text left to right. At each position take the longest pᵢ that starts there (POSIX leftmost-longest), emit rᵢ, and continue *after* the match. Where no pattern starts, copy one character.

This is a rational function Σ\* → Σ\*, a mapping computable by a finite-state transducer. Because the decision at position j depends only on the next L = max|pᵢ| characters, the transducer is subsequential with delay L−1: deterministic, outputting each character at most L−1 steps late.

Simultaneous and sequential application differ. Applying the rules one at a time composes k separate functions, which gives a different function:

| Rules | Text | Simultaneous (sanstr) | Sequential |
|---|---|---|---|
| a→b, b→a | `ab` | `ba` (a swap) | `aa` |
| cat→dog, category→class | `category` | `class` | `dogegory` |

`sanstr explain rules` uses Aho–Corasick over the replacement texts to warn when a rule's output contains another rule's pattern, which is exactly the case where the two semantics differ.

### 6.2 Aho–Corasick

The search language Σ\*(p₁|…|p_k) is regular, and the Aho–Corasick automaton is its DFA, built directly from the trie of patterns:

- **goto**: the trie edges
- **fail(s)**: the longest proper suffix of s that is also a trie node, which generalises KMP's failure function from one pattern to a trie
- **output(s)**: the patterns ending at s, chained by dictionary-suffix links

Construction is linear in the total pattern length (a BFS). Scanning is O(n + z) for z matches, *independent of k*.

sanstr's version is a lazy DFA. The goto/fail walk for (state, character) is computed the first time it is needed and stored in a table, so every later step costs one dictionary lookup. Only the transitions the input actually exercises are ever built. This is RE2's strategy. ([aho.py](../sanstr/automata/aho.py))

### 6.3 The trie-compiled regex (the default)

Pure-Python Aho–Corasick costs roughly 100 ns per character. Python's `re` runs in C, but a flat alternation `p₁|p₂|…|p_k` tries every alternative at every position, which is O(n·k).

sanstr compiles the trie itself into a regex, factoring alternatives by common prefix:

```
{foo, foobar, fox, bar}  →  (?:bar|fo(?:o(?:bar)?|x))
```

At every node the alternatives start with distinct characters, so the backtracking engine tries at most one branch per character and walks the trie like a DFA. Children are emitted before the greedy "stop here" option `?`, which yields leftmost-*longest* matches. If prefix sharing is pathological, nesting would exceed `sre`'s limits, so sanstr falls back to a length-sorted flat alternation, which is still leftmost-longest.

Measured with 1,990 patterns on 2 MB: trie regex 101 ms, flat alternation 2.97 s (29× slower), pure-Python Aho–Corasick 237 ms. The trie regex and Aho–Corasick are checked to produce identical output on every run of the benchmark and on 3,000 random cases in the tests.

### 6.4 Streaming with bounded lookahead

**Theorem.** For a finite pattern set with maximum length L, the leftmost-longest decision at position j depends only on text[j, j+L).

**Consequence.** Process input in chunks and keep a buffer. Every match that *starts* before |buffer| − (L−1) is final, so the output up to that point can be emitted and the rest carried into the next chunk. Memory is O(chunk + L) however large the file is, and the output is identical to a whole-file pass. Whole-word mode adds one character of look-behind context and one of look-ahead. A property test checks random texts split at random positions against the whole-text result.

General regexes have unbounded lookahead. Deciding the longest match of `a.*b` may need the rest of the file, which is why `--regex` reads files whole. The limit comes from the language class, not from the implementation.

---

## 7. Single-pattern search

| Algorithm | Idea | Worst case | Typical | Extra space |
|---|---|---|---|---|
| **KMP** | prefix function π gives a DFA with m+1 states | Θ(n) | Θ(n) | O(m) |
| **Boyer–Moore–Horspool** | compare from the right, skip by a bad-character table | O(nm) | O(n/m) | O(σ) |
| **Two-Way** (Crochemore–Perrin) | critical factorisation of the pattern | O(n) | sublinear | **O(1)** |
| **CPython fastsearch** | Two-Way for long needles, Horspool/Sunday with a bloom filter otherwise | O(n) | sublinear | O(1) |

π(i) is the length of the longest proper prefix of p[0..i] that is also a suffix. On a mismatch KMP falls back to π instead of re-reading text, so the scan is online: it holds O(m) state and never looks backwards, and `KMPMatcher.feed()` accepts a stream chunk by chunk.

sanstr's default single-pattern engine is `bytes.replace` on the file's raw bytes, which is CPython's fastsearch in C, about 1.2 GB/s in our measurements. KMP and Horspool are available as `--engine kmp|horspool` and are used as independent oracles in tests.

**Why searching raw bytes is correct.** UTF-8 is *self-synchronising*: lead bytes and continuation bytes come from disjoint ranges, so the encoding of a valid string can occur in valid UTF-8 text only at character boundaries. A byte-level match of an encoded needle is therefore always a character-level match. sanstr skips decoding and encoding entirely on this path.

---

## 8. Escaping: a pair of inverse transducers

Reserved tokens: `\` `{{` `}}` `$$` `[[` `]]` `->` `|`.

- **escape** puts `\` before each reserved token found by a left-to-right scan, and before any backslash that is followed by a backslash or a reserved token. A lone backslash, as in `C:\Users`, is left alone.
- **unescape** deletes the `\` from each `\T` where T is a backslash or a reserved token. This is exactly the rule the template lexer applies.

Both are deterministic transducers with at most two characters of lookahead (to tell `{` from `{{`). That makes them *subsequential*.

**Claim.** unescape ∘ escape = id, and render(escape(s), {}) = s.

*Sketch.* Follow escape's leftmost scan. Each position copies one ordinary character, or emits `\` plus a token, or emits `\\` for a backslash that precedes a token or a backslash. unescape's scan of the result lines up with those same positions. It turns each `\T` back into T, and leaves every lone `\` it meets as a literal, because escape left that backslash alone, so in s it was not followed by a token. By induction on the number of positions, the original string comes back. The lexer applies the same rule, so rendering gives s as well. ∎ Both properties are also tested on 5,000 random strings over the reserved alphabet.

---

## 9. Case conversion: a Mealy machine

Identifier styles (`camelCase`, `snake_case`, `HTTPServer`, `ÉcoleNormale`) are spellings of one underlying word list. Recovering that list is a transduction over the character classes U (uppercase), L (lowercase or digit) and S (separator):

| state \ input | U | L | S |
|---|---|---|---|
| START | → UPPER (open word) | → LOWER (open) | → START |
| LOWER | → UPPER (**cut**) | → LOWER | → START (cut) |
| UPPER | → ACRO | → LOWER | → START (cut) |
| ACRO | → ACRO | → LOWER (**cut before the previous U**) | → START (cut) |

The transition ACRO --L--> LOWER splits `HTTPServer` as `HTTP | Server`, which needs one character of delay. Classes come from `str.isupper`/`str.islower`, so the machine handles Unicode. `camel`, `pascal`, `snake`, `kebab` and `constant` are all one join over the word list. ([text.py](../sanstr/text.py))

---

## 10. Approximate matching

When a variable, filter, template or command is misspelled, sanstr suggests the nearest valid name ("did you mean 'name'?"). "Nearest" is the optimal string alignment distance: Levenshtein distance plus adjacent transpositions, computed by dynamic programming:

```
D[i][j] = min( D[i-1][j] + 1,                      deletion
               D[i][j-1] + 1,                      insertion
               D[i-1][j-1] + [a_i ≠ b_j],          substitution
               D[i-2][j-2] + 1   if a_i a_{i-1} = b_{j-1} b_j )   transposition
```

Only distances ≤ k ≈ |word|/3 matter, so only the diagonal band |i − j| ≤ k is computed (Ukkonen's cut-off), and the computation stops as soon as a whole row exceeds k. Cost is O(k·min(n, m)) instead of O(nm). Tests check the banded result against the full table on 2,000 random pairs for every k.

---

## 11. Diff: LCS via Myers

`--diff` previews and `sanstr diff` need the shortest edit script between two line sequences. Its length D relates to the longest common subsequence L by D = N + M − 2L, so finding one finds the other.

Myers' algorithm (1986) walks the *edit graph*. Diagonal edges are free matches, and horizontal or vertical edges are deletions or insertions. It extends furthest-reaching paths along diagonals k = x − y for d = 0, 1, 2, …, and stops at the first d that reaches the end. That takes O((N+M)·D) time, which is near-linear when files are similar, the usual case for a diff.

sanstr also trims the common prefix and suffix first, so a one-line change in a 10,000-line file costs O(N). The matched diagonals form an LCS, `strings.lcs()`. Tests check against a quadratic LCS table that the script is valid (applying it to A gives B) and minimal. `sanstr diff --words` runs the same algorithm over word tokens.

---

## 12. Rename plans

A rename rule defines a partial function f on names. On a concrete directory, sanstr builds the finite map {src ↦ f(src)} and checks it *before touching the disk*:

1. **Safety:** every target is a non-empty relative path that does not escape the root (no `..`, no absolute paths).
2. **Injectivity:** no two sources share a target. On a case-insensitive filesystem, detected by a probe file, targets are compared after case-folding, i.e. in the quotient of names by the casefold equivalence.
3. **No clobbering:** a target may not overwrite a file that is not itself moving away.

Executing in place is the parallel-move problem from register allocation. The functional graph src → dst of an injective map is a disjoint union of chains and cycles:

- Chains are executed from the free end backwards, so `a→b→c` runs as `b→c` then `a→b`.
- Each cycle `a→b→…→a` is broken with *one* temporary name, exactly as swapping two variables needs one temporary.
- Case-only renames such as `readme→README` on case-insensitive filesystems go through a temporary as well.

The schedule is O(n), and every completed step is logged: if a step fails, earlier steps are undone in reverse order. A simulation test checks 500 random injective maps on a model filesystem and asserts that no step ever overwrites a pending file and that every file ends at its target.

---

## 13. Static analysis: SAT and SMT

### 13.1 Dead branches

For each chain `IF c₀ … ELIF c₁ … ELSE …`, branch i is reachable iff

```
path ∧ ¬c₀ ∧ … ∧ ¬c_{i−1} ∧ c_i     is satisfiable
```

where *path* is the conjunction of the conditions of the enclosing branches.

**With Z3.** Each reference `$$x` becomes three unknowns: its text S (String), whether it is numeric P (Bool) and its numeric value N (Real). Each comparison is encoded with the evaluator's exact rule:

| Template | Formula |
|---|---|
| `$$age > 18` | (P ∧ N > 18) ∨ (¬P ∧ S > "18") — numeric, else lexicographic |
| `$$r == "admin"` | (P_r ∧ P_lit ∧ N_r = N_lit) ∨ (¬(P_r ∧ P_lit) ∧ S = "admin"), and False if r holds a boolean |
| `$$n startswith "Dr"` | PrefixOf("Dr", S) |
| `$$s contains "x"` | if s is a list, an opaque Boolean, else Contains(S, "x") |
| anything else (filters, `matches`) | an opaque Boolean keyed by its source text |

**Soundness.** Every real evaluation produces values that satisfy these formulas: opaque atoms can take any value, and the other encodings are exact. The encoding therefore *over-approximates* what can really happen, so UNSAT means the branch is really dead. SAT proves nothing, and sanstr only ever reports UNSAT results. Path conditions are cleared when entering a new scope (block, FOR) and after SET, where a variable's meaning can change.

**Without Z3.** The same check runs on the propositional skeleton. Every atom becomes a Boolean variable, the formula is converted to CNF by the Tseitin transformation (linear size, equisatisfiable), and a DPLL solver with unit propagation and pure-literal elimination decides it. This is weaker, since it cannot see that `$$age > 30` implies `$$age > 18`, but still sound. Tests compare the DPLL solver against brute-force truth tables on 600 random formulas. ([analysis/logic.py](../sanstr/analysis/logic.py))

### 13.2 Can a rename rule ever collide?

The question is about the rule, not about one directory:

```
∃ x, y ∈ L(pattern).  x ≠ y  ∧  f(x) = f(y)
```

Captures become String unknowns constrained by regular-membership atoms (`InRe`), and names and targets become concatenations. Z3's string solver decides the query:

- **UNSAT** proves the rule injective for *every possible* set of files.
- **SAT** gives two names. sanstr re-runs them through the real matcher. If they really collide, they are reported as a counterexample, e.g. `'0_0.txt' and '0_1.txt' would both become '0.txt'`.

**Ambiguity.** Python's regex engine splits a name into captures *greedily*, while the formula allows any split. sanstr first asks Z3 whether the pattern is ambiguous, meaning some name splits two ways. If it is not, the solver's split is the only split and the result is exact. If it is, sanstr runs a short counterexample-guided refinement loop: each candidate that fails the concrete check is blocked and the solver is asked again. When no real collision appears, sanstr reports `possible-collision` together with the ambiguity, and does not claim a proof. `*_* → {2}_{1}` is such a case: it is injective under greedy splitting, but proving that would require modelling greediness.

**Decidability.** Word equations with regular constraints are decidable (Makanin, Plandowski, Schulz), but adding length constraints and the other features solvers support leads to open or undecidable fragments. Z3 is therefore incomplete and may answer *unknown*. sanstr treats *unknown* as "not proved" and never as "safe".

---

## 14. Summary

| Problem | Algorithm | Time | Notes |
|---|---|---|---|
| Parse declarations | line DFA | O(n) | ranges are lazy |
| Lex templates | skip-scan + DFA tokens | O(n) | plain text at C speed |
| Parse templates | LL(1) DPDA | O(tokens) | explicit stack, no recursion limit |
| Parse conditions | Pratt | O(tokens) | no `eval` |
| Render | tree walk, one join | O(output) | compile once, render many |
| Glob → minimal DFA | Thompson, Rabin–Scott, Hopcroft | O(2^m) worst, O(k·n log n) min | state budget |
| Glob overlap / inclusion | product BFS | O(\|A\|·\|B\|·k) | shortest witness |
| k-pattern search | Aho–Corasick / trie regex | O(n + z) | lazy DFA |
| 1-pattern search | Two-Way / KMP / Horspool | O(n) | bytes, no decoding |
| Streaming replace | bounded-delay transducer | O(n), O(L) memory | literal rules only |
| Suggestions | banded OSA DP | O(k·min(n,m)) | early exit |
| Diff / LCS | Myers | O((N+M)·D) | prefix/suffix trimming |
| Rename execution | parallel-move sequencing | O(n) | one temp per cycle, rollback |
| Dead branches | Tseitin + DPLL, or Z3 | NP-complete / undecidable fragments | sound over-approximation |
| Rename injectivity | Z3 string theory + refinement | semi-decision | exact when unambiguous |
