"""端到端演示：覆打表格的取证判定。

运行：
    python3 -I demo.py

场景（合成数据）
----------------
字模 A 的点阵为 {(0,0),(1,0)}，字模 B 的点阵为 {(0,0),(2,0)}。
候选动作历史固定为：
    打 A（列0）→ 退格 → 覆打 B（列0）→ 退格 → 纠错 B
纠错提走最新的 B 层后，A 的旧笔画重新可见；色带上 A、B 两次击打印迹
都仍保留；纠错带上留有被提走的 B。
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from typewriter_forensics import (  # noqa: E402
    Backspace,
    Correct,
    CorrectionObservation,
    Glyph,
    IMPOSSIBLE,
    NECESSARY,
    POSSIBLE,
    PaperObservation,
    Problem,
    RibbonObservation,
    Strike,
    solve,
)

VERDICT_CN = {
    NECESSARY: "必然（所有相容历史都打过）",
    POSSIBLE: "可能（部分相容历史打过）",
    IMPOSSIBLE: "不可能（没有相容历史打过）",
    "contradiction": "输入矛盾，无相容历史",
}


def main():
    glyph_a = Glyph.of("A", {(0, 0), (1, 0)})
    glyph_b = Glyph.of("B", {(0, 0), (2, 0)})

    actions = [
        Strike("A"),
        Backspace(),
        Strike("B"),
        Backspace(),
        Correct("B"),
    ]
    problem = Problem.create(
        glyphs=[glyph_a, glyph_b],
        step_candidates=[[action] for action in actions],
        move_range=(0, 3),
        ribbon_observation=RibbonObservation(("A", "B")),
        ribbon_offset_range=(0, 0),
        correction_observation=CorrectionObservation(("B",)),
        correction_offset_range=(0, 0),
        paper_observations=[
            PaperObservation(column=0, observed=frozenset(glyph_a.dots))
        ],
        queries=[(0, "A"), (0, "B")],
    )

    result = solve(problem)
    print("求解状态:", result.status)
    print("相容动作历史数:", len(result.compatible_histories))

    witness = result.witnesses[0]
    print("采用偏移: 色带 =", witness.ribbon_offset,
          "纠错带 =", witness.correction_offset)
    print("列0 最终可见点阵:", sorted(witness.final_visible[0]))
    print("色带残留印迹（纠错不抹除）:",
          dict(witness.replay.final_state.ribbon))
    print("纠错带印迹:",
          dict(witness.replay.final_state.correction_tape))
    print()
    for verdict in result.queries:
        print(
            f"询问 列{verdict.column} 是否曾打过 {verdict.glyph}: "
            f"{VERDICT_CN[verdict.verdict]}"
        )


if __name__ == "__main__":
    main()
