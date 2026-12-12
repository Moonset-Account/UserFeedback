"""Convenience alias for the B21 sign-count implementation.

The canonical implementation lives in :mod:`signcount`; ``verify.py`` imports
that module directly.  This file is provided so that harnesses expecting a
project module named ``solution`` can import the same, tested API without
duplicating any logic.
"""

from signcount import (  # noqa: F401
    BUDGET_64BIT_WORDS_TOTAL,
    CODES_PER_WORD,
    METRIC_M,
    METRIC_STEPS,
    CommMeter,
    counts_from_packed_pair,
    exchange_packed,
    four_counts,
    generate_x,
    main,
    metered_worker,
    pack_signs,
    packed_word_count,
    run_case,
    tier_dims,
    unpack_signs,
    worker,
)

__all__ = [
    "BUDGET_64BIT_WORDS_TOTAL",
    "CODES_PER_WORD",
    "METRIC_M",
    "METRIC_STEPS",
    "CommMeter",
    "counts_from_packed_pair",
    "exchange_packed",
    "four_counts",
    "generate_x",
    "main",
    "metered_worker",
    "pack_signs",
    "packed_word_count",
    "run_case",
    "tier_dims",
    "unpack_signs",
    "worker",
]
