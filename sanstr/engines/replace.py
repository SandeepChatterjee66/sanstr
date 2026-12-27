"""Find-and-replace over text, files and directory trees.

Semantics
---------
A rule set {f1→r1, …, fk→rk} is applied *simultaneously* in one left-to-
right pass with leftmost-longest matching.  That is a rational function
(a one-way transducer), and it differs from applying the rules one after
another: with ``a->b`` and ``b->a``, sequential application maps "ab" to
"aa", simultaneous application correctly swaps it to "ba".

Engine selection (``engine="auto"``)
------------------------------------
=====================  =====================================================
rules                  engine
=====================  =====================================================
1 literal, no flags    ``builtin``: ``bytes.replace`` on raw UTF-8 bytes —
                       CPython's Two-Way/Horspool fastsearch in C, no
                       decoding.  Valid because UTF-8 is self-synchronising:
                       a valid UTF-8 needle can only match at character
                       boundaries.
k literals / -i / -w   ``trie``: the rule set compiled to a prefix-factored
                       regex (see :func:`sanstr.automata.aho.trie_regex`),
                       executed by ``re`` in C.
--regex                ``regex``: Python ``re``; several rules are joined
                       into one alternation (rule order breaks ties).
=====================  =====================================================

``kmp``, ``horspool`` and ``aho`` are available explicitly; they are pure
Python and serve as streaming engines and as independent oracles in tests.

Streaming
---------
A finite literal set has a *bounded* match length L, so whether a match
starts at position p depends only on text[p : p+L].  Large files are
therefore processed in chunks, holding back L-1 characters (plus one of
context for whole-word mode) — constant memory, identical output.  General
regexes have unbounded lookahead, which is why ``--regex`` reads whole files.
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from ..automata.aho import AhoCorasick, trie_regex
from ..errors import PatternError
from ..strings import horspool_find_all, kmp_find_all
from ..text import preserve_case as _preserve_case

ENGINES = ("auto", "builtin", "trie", "regex", "aho", "kmp", "horspool")


def split_rule(text: str, strip: bool = True) -> Tuple[str, str]:
    """Split ``find->replace`` on the first unescaped ``->``.

    ``\\->`` is a literal arrow.  Surrounding whitespace is trimmed; wrap a
    side in double quotes to keep spaces (``" a"->"b "``).
    """
    i = 0
    while True:
        k = text.find("->", i)
        if k < 0:
            raise PatternError(f"no '->' in rule {text!r}", hint="rules look like 'find->replace' (escape a literal arrow as \\->)")
        if k > 0 and text[k - 1] == "\\" and not (k > 1 and text[k - 2] == "\\"):
            i = k + 2
            continue
        break
    find, repl = text[:k], text[k + 2 :]
    return _side(find, strip), _side(repl, strip)


def _side(s: str, strip: bool = True) -> str:
    if strip:
        s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        s = s[1:-1]
    return s.replace("\\->", "->")


def load_rules(path: str) -> List[Tuple[str, str]]:
    """One ``find->replace`` per line; blank lines and ``#`` comments ignored."""
    out = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            s = line.rstrip("\n").rstrip("\r")
            if not s.strip() or s.lstrip().startswith("#"):
                continue
            try:
                out.append(split_rule(s))
            except PatternError as e:
                raise PatternError(e.message, source=path, line=lineno, snippet=s, hint=e.hint)
    return out


@dataclass
class Replacer:
    rules: Sequence[Tuple[str, str]]
    regex: bool = False
    ignore_case: bool = False
    word: bool = False
    preserve_case: bool = False
    engine: str = "auto"
    plan: str = field(init=False, default="")

    def __post_init__(self) -> None:
        if not self.rules:
            raise PatternError("no replacement rules given")
        if self.engine not in ENGINES:
            raise PatternError(f"unknown engine {self.engine!r}", hint="choose one of: " + ", ".join(ENGINES))
        if self.preserve_case:      # Foo/FOO/foo must all match for their case to be carried over
            self.ignore_case = True
        for f, _ in self.rules:
            if f == "":
                raise PatternError("the 'find' side of a rule is empty")
        self._compile()

    # -- compilation ----------------------------------------------------------
    def _compile(self) -> None:
        self._aho: Optional[AhoCorasick] = None
        self._rx: Optional[re.Pattern] = None
        self._rule_rx: List[re.Pattern] = []
        flags = re.IGNORECASE if self.ignore_case else 0
        if self.regex:
            if self.engine not in ("auto", "regex"):
                raise PatternError(f"engine {self.engine!r} only handles literal rules")
            try:
                self._rule_rx = [re.compile(f, flags | re.MULTILINE) for f, _ in self.rules]
            except re.error as e:
                raise PatternError(f"invalid regular expression: {e}")
            body = "|".join(f"(?P<_r{i}>{f})" for i, (f, _) in enumerate(self.rules)) \
                if len(self.rules) > 1 else self.rules[0][0]
            if self.word:
                body = rf"(?<!\w)(?:{body})(?!\w)"
            self._rx = re.compile(body, flags | re.MULTILINE)
            self.kind = "regex"
            self.maxlen = None
            self.plan = f"regex engine (Python re), {len(self.rules)} rule(s)"
            return
        table: Dict[str, str] = {}
        for f, r in self.rules:
            key = f.lower() if self.ignore_case else f
            if key in table and table[key] != r:
                raise PatternError(f"conflicting rules for {f!r}" + (" (rules collide under --ignore-case)" if self.ignore_case else ""),
                                   hint="each find text may map to only one replacement")
            table[key] = r
        self._table = table
        finds = list(dict.fromkeys(f.lower() if self.ignore_case else f for f, _ in self.rules))
        self._finds = finds
        self.maxlen = max(len(f) for f in finds)
        simple = not (self.ignore_case or self.word or self.preserve_case)
        eng = self.engine
        if eng == "auto":
            eng = "builtin" if simple and len(finds) == 1 else "trie"
        if eng in ("builtin", "kmp", "horspool") and (len(finds) > 1 or not simple):
            raise PatternError(f"engine {eng!r} handles exactly one case-sensitive literal rule")
        if eng == "aho" and (self.word or self.ignore_case):
            raise PatternError("engine 'aho' does not support --word or --ignore-case", hint="use --engine trie")
        self.kind = eng
        pat = trie_regex(finds) if len(finds) > 1 else re.escape(finds[0])
        if self.word:
            pat = rf"(?<!\w)(?:{pat})(?!\w)"
        self._rx = re.compile(pat, flags)
        if eng == "aho":
            self._aho = AhoCorasick(finds)
        self.plan = {
            "builtin": "single literal → CPython fastsearch (Two-Way / Horspool) on raw bytes",
            "trie": f"{len(finds)} literal(s) → prefix-factored trie regex in C"
                    + (", case-insensitive" if self.ignore_case else "") + (", whole words" if self.word else ""),
            "aho": f"Aho–Corasick lazy DFA, {self._aho.states if self._aho else 0} states",
            "kmp": "Knuth–Morris–Pratt (prefix-function automaton)",
            "horspool": "Boyer–Moore–Horspool (bad-character skips)",
        }[eng]

    # -- core -----------------------------------------------------------------
    def _repl_for(self, matched: str) -> str:
        r = self._table[matched.lower() if self.ignore_case else matched]
        return _preserve_case(matched, r) if self.preserve_case else r

    def _repl_match(self, m: re.Match) -> str:
        if self.regex:
            if len(self._rule_rx) == 1:
                rep = m.expand(self.rules[0][1])
                return _preserve_case(m.group(0), rep) if self.preserve_case else rep
            idx = int(m.lastgroup[2:]) if m.lastgroup and m.lastgroup.startswith("_r") else \
                next(i for i in range(len(self.rules)) if m.group(f"_r{i}") is not None)
            sub = self._rule_rx[idx].match(m.string, m.start())
            rep = sub.expand(self.rules[idx][1]) if sub else m.group(0)
            return _preserve_case(m.group(0), rep) if self.preserve_case else rep
        return self._repl_for(m.group(0))

    def sub(self, text: str) -> Tuple[str, int]:
        """Replace in ``text``; returns (new text, number of replacements)."""
        k = self.kind
        if k == "builtin":
            f = self._finds[0]
            n = text.count(f)
            return (text.replace(f, self._table[f]), n) if n else (text, 0)
        if k in ("kmp", "horspool"):
            f = self._finds[0]
            starts = (kmp_find_all if k == "kmp" else horspool_find_all)(text, f)
            return _splice(text, [(s, s + len(f), self._table[f]) for s in starts]), len(starts)
        if k == "aho":
            spans = [(s, e, self._table[self._finds[i]]) for s, e, i in self._aho.finditer(text)]
            return _splice(text, spans), len(spans)
        n = 0

        def cb(m: re.Match) -> str:
            nonlocal n
            n += 1
            return self._repl_match(m)

        out = self._rx.sub(cb, text)
        return (out, n) if n else (text, 0)

    def sub_bytes(self, data: bytes) -> Optional[Tuple[bytes, int]]:
        """Byte-level fast path (UTF-8, single literal); None if not applicable."""
        if self.kind != "builtin":
            return None
        f = self._finds[0].encode("utf-8", "surrogateescape")
        n = data.count(f)
        if not n:
            return data, 0
        return data.replace(f, self._table[self._finds[0]].encode("utf-8", "surrogateescape")), n

    @property
    def streamable(self) -> bool:
        return self.maxlen is not None

    def stream(self, chunks: Iterable[str], stats: Dict[str, int]) -> Iterator[str]:
        """Streaming replacement with bounded hold-back (literal rules only)."""
        if self.maxlen is None:
            raise PatternError("regex rules cannot be streamed (unbounded lookahead)")
        rx = self._rx if self._rx is not None else re.compile(re.escape(self._finds[0]))
        repl = self._repl_match
        keep = 1 if self.word else 0
        margin = self.maxlen - 1 + (1 if self.word else 0)
        buf = ""
        ctx = 0
        count = 0
        for chunk in chunks:
            if not chunk:
                continue
            buf += chunk
            limit = len(buf) - margin
            if limit <= ctx:
                continue
            out: List[str] = []
            pos = ctx
            for m in rx.finditer(buf, ctx):
                if m.start() >= limit:
                    break
                out.append(buf[pos : m.start()])
                out.append(repl(m))
                pos = m.end()
                count += 1
            cut = max(pos, limit)
            out.append(buf[pos:cut])
            yield "".join(out)
            start = max(cut - keep, 0)
            ctx = cut - start
            buf = buf[start:]
        out = []
        pos = ctx
        for m in rx.finditer(buf, ctx):
            out.append(buf[pos : m.start()])
            out.append(repl(m))
            pos = m.end()
            count += 1
        out.append(buf[pos:])
        stats["replacements"] = stats.get("replacements", 0) + count
        yield "".join(out)


def _splice(text: str, spans: Sequence[Tuple[int, int, str]]) -> str:
    if not spans:
        return text
    out: List[str] = []
    pos = 0
    for s, e, r in spans:
        out.append(text[pos:s])
        out.append(r)
        pos = e
    out.append(text[pos:])
    return "".join(out)


def read_chunks(f, size: int, encoding: str = "utf-8") -> Iterator[str]:
    dec = codecs.getincrementaldecoder(encoding)(errors="surrogateescape")
    while True:
        b = f.read(size)
        if not b:
            tail = dec.decode(b"", final=True)
            if tail:
                yield tail
            return
        yield dec.decode(b)
