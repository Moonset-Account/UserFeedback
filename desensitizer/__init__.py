"""Desensitizer for a small self-contained expression language.

Public API:
    desensitize(source, restricted_names=..., restricted_literals=...)
    verify_output(source, sanitized, ...)
    parse(source), resolve(root)
    chromatic_number(nodes, edges), brute_force_chromatic(nodes, edges)

See README.md for the language grammar and the sanitization rules.
"""

from .ast import (
    Add,
    Binding,
    Call,
    Fun,
    Let,
    Node,
    Number,
    String,
    VarRef,
    Variable,
    walk,
)
from .coloring import brute_force_chromatic, chromatic_number
from .desensitizer import (
    DesensitizationResult,
    DesensitizeError,
    desensitize,
    verify_output,
)
from .lexer import LexError, tokenize
from .parser import ParseError, parse, parse_tokens
from .resolver import ResolveError, resolve

__all__ = [
    "Add",
    "Binding",
    "Call",
    "DesensitizationResult",
    "DesensitizeError",
    "Fun",
    "LexError",
    "Let",
    "Node",
    "Number",
    "ParseError",
    "ResolveError",
    "String",
    "VarRef",
    "Variable",
    "brute_force_chromatic",
    "chromatic_number",
    "desensitize",
    "parse",
    "parse_tokens",
    "resolve",
    "tokenize",
    "verify_output",
    "walk",
]
