"""card_reviewer — 生成规则审查器 (generation-rule reviewer for two-card
transparent-share drill patterns).

The package implements the review required by the task statement:

1. For every allowed pair of binary secret patterns, enumerate the EXACT
   whole-card distribution observable by one custodian (including the
   batch-shared / per-cell permutation randomness) and decide whether the
   two distributions are identical.  When they differ, report one witness
   observation together with its exact probabilities on both sides.
2. Exhaustively check, for every input registration offset and the declared
   transparency combination rule, whether the public threshold decodes the
   original binary image from the superimposed cards for every possible
   printing outcome.

Only the Python standard library is used.  All probabilities are exact
``fractions.Fraction`` values.
"""

from .errors import CardReviewerError, RequestValidationError, RuleValidationError
from .model import (
    Candidate,
    ComparisonItem,
    GenerationRule,
    RegistrationOffset,
    ReviewRequest,
    PixelRule,
    coerce_bits,
    parse_exact_fraction,
    pattern_to_blocks,
)
from .distribution import (
    build_card_distribution,
    build_joint_card_distribution,
    position_marginals,
)
from .review import (
    ComparisonResult,
    Difference,
    ItemReview,
    ReviewReport,
    compare_patterns,
    review_rule,
)
from .reconstruction import (
    DecodeFailure,
    ReconstructionCheck,
    ReconstructionReport,
    overlay_decode,
    verify_reconstruction,
)
from .io import load_request, report_to_dict, run_request, main as cli_main

__version__ = "1.0.0"

__all__ = [
    # errors
    "CardReviewerError",
    "RuleValidationError",
    "RequestValidationError",
    # model
    "Candidate",
    "PixelRule",
    "GenerationRule",
    "RegistrationOffset",
    "ComparisonItem",
    "ReviewRequest",
    "coerce_bits",
    "parse_exact_fraction",
    "pattern_to_blocks",
    # distributions
    "build_card_distribution",
    "build_joint_card_distribution",
    "position_marginals",
    # security review
    "Difference",
    "ComparisonResult",
    "ItemReview",
    "ReviewReport",
    "compare_patterns",
    "review_rule",
    # reconstruction
    "DecodeFailure",
    "ReconstructionCheck",
    "ReconstructionReport",
    "overlay_decode",
    "verify_reconstruction",
    # IO / CLI
    "load_request",
    "report_to_dict",
    "run_request",
    "cli_main",
    "__version__",
]
