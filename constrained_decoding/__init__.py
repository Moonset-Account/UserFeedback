"""Forkable constrained decoding for byte-fragment vocabularies.

Public entry points are re-exported from :mod:`constrained_decoding`.
"""

from .errors import (
    ConstrainedDecodingError,
    EosNotAllowed,
    GrammarError,
    SessionEnded,
    TokenNotAllowed,
)
from .grammar import Grammar, Nonterminal, Production, Terminal, visible_prefix_text
from .vocab import Token, Vocabulary
from .earley import ByteGrammar, ByteEarley, Analysis, compile_byte_grammar
from .engine import CompletionOracle
from .decoder import AllowedTokens, DecodeState, Decoder, Session, allowed_tokens
from .search import Beam, BeamResult, Completion, beam_search, enumerate_completions

__version__ = "1.0.0"

__all__ = [
    "__version__",
    # grammar
    "Grammar",
    "Production",
    "Terminal",
    "Nonterminal",
    "visible_prefix_text",
    # vocabulary
    "Vocabulary",
    "Token",
    # parser / engine (mostly internal but useful for inspection)
    "ByteGrammar",
    "ByteEarley",
    "Analysis",
    "compile_byte_grammar",
    "CompletionOracle",
    # decoding API
    "AllowedTokens",
    "DecodeState",
    "Decoder",
    "Session",
    "allowed_tokens",
    # search
    "Completion",
    "Beam",
    "BeamResult",
    "enumerate_completions",
    "beam_search",
    # errors
    "ConstrainedDecodingError",
    "GrammarError",
    "TokenNotAllowed",
    "EosNotAllowed",
    "SessionEnded",
]
