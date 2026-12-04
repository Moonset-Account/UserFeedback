"""Exact-fraction block speculative decoder.

Public API
----------
Core objects:
    TokenTree              exact rational conditional token-probability tree
    RationalTape           one purpose-specific rational random-number band
    Tapes                  bundle of the four independent bands
    BlockDecoder           stateful block decoder with snapshot/restore
    Checkpoint             JSON-safe checkpoint data
    DecodeResult           tokens, visited prefixes, tape cursors
    Visit                  one recorded tree access
    decode                 one-shot convenience entry point

Exact probability verification:
    exact_check.verify_small_tree
    exact_check.assert_distribution_matches
    exact_check.exact_decoder_distribution
    exact_check.target_autoregressive_distribution
    exact_check.DistributionReport

Rational helpers:
    rational.Fraction (re-exported from the standard library)
    rational.inverse_cdf_token
    rational.acceptance_holds
    rational.positive_residual
    rational.sample_residual

Synthetic helpers:
    tapes.Tapes.synthetic
    tapes.grid_tape
"""

from fractions import Fraction

from .decoder import (
    AcceptanceDecision,
    BlockDecoder,
    BonusDecision,
    Checkpoint,
    CorrectionDecision,
    DecodeResult,
    DraftProposal,
    Visit,
    decode,
)
from .exact_check import (
    DistributionReport,
    assert_distribution_matches,
    exact_decoder_distribution,
    target_autoregressive_distribution,
    verify_small_tree,
)
from .rational import (
    acceptance_holds,
    inverse_cdf_token,
    positive_residual,
    sample_residual,
)
from .tapes import (
    PURPOSE_ACCEPT,
    PURPOSE_BONUS,
    PURPOSE_CORRECT,
    PURPOSE_DRAFT,
    RationalTape,
    TapeExhaustedError,
    Tapes,
    grid_tape,
)
from .synthetic import complete_tree, paired_synthetic_trees, deterministic_band
from .trees import MissingPrefixError, TokenTree, TreeError

__all__ = [
    # rational
    "Fraction",
    "acceptance_holds",
    "inverse_cdf_token",
    "positive_residual",
    "sample_residual",
    # trees
    "TokenTree",
    "TreeError",
    "MissingPrefixError",
    # tapes
    "RationalTape",
    "TapeExhaustedError",
    "Tapes",
    "grid_tape",
    "complete_tree",
    "paired_synthetic_trees",
    "deterministic_band",
    "PURPOSE_DRAFT",
    "PURPOSE_ACCEPT",
    "PURPOSE_CORRECT",
    "PURPOSE_BONUS",
    # decoder
    "BlockDecoder",
    "Checkpoint",
    "DecodeResult",
    "Visit",
    "DraftProposal",
    "AcceptanceDecision",
    "CorrectionDecision",
    "BonusDecision",
    "decode",
    # exact check
    "verify_small_tree",
    "assert_distribution_matches",
    "exact_decoder_distribution",
    "target_autoregressive_distribution",
    "DistributionReport",
]

__version__ = "1.0.0"
