"""sanstr — templating, find/replace and renaming built on finite automata.

Public API (stable)::

    from sanstr import Template, render, Replacer, Glob, escape, unescape, load_declarations

    Template("{{ Hello $$name! }}").render(names=["Ada", "Alan"])
    Replacer([("colour", "color"), ("flavour", "flavor")]).sub(text)   # -> (new_text, count)
    Glob("IMG_*.jpg").match("IMG_0042.jpg")                           # -> ('0042',)

Layers (each reusable on its own)::

    sanstr.automata   CharSet/Alphabet, NFA/DFA (subset construction, Hopcroft),
                      globs, Aho–Corasick, trie-compiled regexes
    sanstr.strings    KMP, Boyer–Moore–Horspool, banded edit distance, Myers diff/LCS
    sanstr.template   lexer (regular) → LL(1) pushdown parser → compiled nodes
    sanstr.engines    replace (files, trees, streaming), rename (validated plans)
    sanstr.analysis   SAT (built-in DPLL) and SMT (Z3) static checks
"""

__version__ = "2.0.0"

from .automata.glob import Glob, compile_glob  # noqa: E402
from .declarations import load as load_declarations, parse_declarations  # noqa: E402
from .engines.replace import Replacer, split_rule  # noqa: E402
from .errors import (  # noqa: E402
    DeclarationError, PatternError, PlanError, RenderError, SanstrError, TemplateSyntaxError,
)
from .escape import escape, unescape  # noqa: E402
from .template import Template, compile_template, render  # noqa: E402
from .template.filters import register as register_filter  # noqa: E402

__all__ = [
    "__version__", "Template", "compile_template", "render", "Replacer", "split_rule", "Glob", "compile_glob",
    "escape", "unescape", "load_declarations", "parse_declarations", "register_filter",
    "SanstrError", "DeclarationError", "TemplateSyntaxError", "RenderError", "PatternError", "PlanError",
]
