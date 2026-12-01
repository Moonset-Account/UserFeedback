"""测试共用构造工具与字模常量。"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typewriter_forensics import (  # noqa: E402
    Backspace,
    Correct,
    Glyph,
    PaperObservation,
    Problem,
    RibbonObservation,
    CorrectionObservation,
    Strike,
)

# 字模点阵：刻意安排包含/交叉/相异关系，便于验证叠印与纠错。
DOTS_A = frozenset({(0, 0), (1, 0)})
DOTS_B = frozenset({(0, 0), (2, 0)})
DOTS_C = frozenset({(5, 5)})
DOTS_D = frozenset({(0, 0), (1, 0)})  # 与 A 同点阵、不同字模标识


def make_glyphs():
    return [
        Glyph.of("A", DOTS_A),
        Glyph.of("B", DOTS_B),
        Glyph.of("C", DOTS_C),
        Glyph.of("D", DOTS_D),
    ]


def build_problem(step_candidates, **kwargs):
    kwargs.setdefault("glyphs", make_glyphs())
    kwargs.setdefault("move_range", (0, 4))
    return Problem.create(step_candidates=step_candidates, **kwargs)


__all__ = [
    "DOTS_A",
    "DOTS_B",
    "DOTS_C",
    "DOTS_D",
    "make_glyphs",
    "build_problem",
    "Strike",
    "Backspace",
    "Correct",
    "PaperObservation",
    "RibbonObservation",
    "CorrectionObservation",
    "Problem",
]
