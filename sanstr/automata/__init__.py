"""Automata engines shared by every part of sanstr.

=================  ==========================================  ====================
Module             Automaton                                   Used by
=================  ==========================================  ====================
``charset``        interval sets, alphabet compression         all automata
``fa``             Thompson NFA, subset construction, Hopcroft  explain, analysis
``glob``           glob → regex (captures) and → NFA            rename, include/exclude
``aho``            Aho–Corasick lazy DFA, trie-compiled regex   replace
=================  ==========================================  ====================
"""

from .aho import AhoCorasick, trie_regex
from .charset import Alphabet, CharSet
from .fa import DFA, NFA, compare, joint_dfas, shortest_witness
from .glob import Glob, compile_glob, expand_target, parse_target

__all__ = [
    "AhoCorasick", "trie_regex", "Alphabet", "CharSet", "DFA", "NFA", "compare",
    "joint_dfas", "shortest_witness", "Glob", "compile_glob", "expand_target", "parse_target",
]
