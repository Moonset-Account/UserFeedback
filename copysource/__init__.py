"""copysource —— 页源核对库。

公开 API::

    from copysource import (
        Tick, CandidateOriginal, Machine, MachineSequence, Booklet,
        Offset, CandidatePath, Page, solve,
    )

    result = solve(originals, booklets, pages)
    result.possible_originals        # {page_id: (original_id, ...)}
    result.necessary_same_pairs      # ((page_a, page_b), ...)
    result.undetermined_pairs        # ((page_a, page_b), ...)，含两种凭据
"""

from .matching import TranslationMatch, find_translations
from .model import (
    Booklet,
    CandidateOriginal,
    CandidatePath,
    Machine,
    MachineSequence,
    Offset,
    Page,
    Tick,
    tick_from_specs,
)
from .rounding import coerce_fraction, round_half_up
from .solver import (
    BookletVerdict,
    PageOption,
    PageVerdict,
    PairEvidence,
    PairVerdict,
    SolveResult,
    solve,
)
from .transform import apply_path, apply_steps, transform_ticks

__all__ = [
    "Tick",
    "CandidateOriginal",
    "Machine",
    "MachineSequence",
    "Booklet",
    "Offset",
    "CandidatePath",
    "Page",
    "tick_from_specs",
    "solve",
    "SolveResult",
    "PageVerdict",
    "PageOption",
    "PairVerdict",
    "PairEvidence",
    "BookletVerdict",
    "round_half_up",
    "coerce_fraction",
    "apply_path",
    "apply_steps",
    "transform_ticks",
    "find_translations",
    "TranslationMatch",
]
