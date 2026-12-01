"""打字机取证解释器公开 API。

快速入口
--------
>>> from typewriter_forensics import (
...     Glyph, Strike, Backspace, Correct, Problem,
...     RibbonObservation, CorrectionObservation, PaperObservation,
...     solve, replay,
... )
"""

from __future__ import annotations

from .machine import (
    ERR_BAD_ACTION,
    ERR_CORRECTION_MISMATCH,
    ERR_OUT_OF_RANGE,
    ERR_PAPER_MISMATCH,
    ERR_RIBBON_MISMATCH,
    ERR_UNKNOWN_GLYPH,
    Layer,
    Replay,
    State,
    StepTrace,
    advance,
    ever_struck,
    initial_state,
    replay,
    visible_dots,
)
from .model import (
    Action,
    Backspace,
    Correct,
    CorrectionObservation,
    Glyph,
    PaperObservation,
    Problem,
    RibbonObservation,
    Strike,
)
from .solver import (
    CONTRADICTION,
    IMPOSSIBLE,
    NECESSARY,
    POSSIBLE,
    Contradiction,
    QueryVerdict,
    SolveResult,
    Witness,
    solve,
)

__all__ = [
    # 模型
    "Glyph",
    "Strike",
    "Backspace",
    "Correct",
    "RibbonObservation",
    "CorrectionObservation",
    "PaperObservation",
    "Problem",
    "Action",
    # 机器
    "Layer",
    "State",
    "StepTrace",
    "Replay",
    "advance",
    "initial_state",
    "replay",
    "visible_dots",
    "ever_struck",
    "ERR_OUT_OF_RANGE",
    "ERR_UNKNOWN_GLYPH",
    "ERR_BAD_ACTION",
    "ERR_RIBBON_MISMATCH",
    "ERR_CORRECTION_MISMATCH",
    "ERR_PAPER_MISMATCH",
    # 求解
    "solve",
    "SolveResult",
    "QueryVerdict",
    "Witness",
    "Contradiction",
    "NECESSARY",
    "POSSIBLE",
    "IMPOSSIBLE",
    "CONTRADICTION",
]
