"""端到端演示：遮挡陷阱 + 文本时序图渲染。"""

from lightseq import (
    Direction,
    FrameSpec,
    LightSpec,
    Problem,
    ReadoutMode,
    Relation,
    RowState,
    SegmentSpec,
    solve,
)

L, D, X = RowState.LIT, RowState.DARK, RowState.OCCLUDED
td1 = ReadoutMode(Direction.TOP_DOWN, 1)

frame = FrameSpec(0, 0, (X, X, L, D))
seg = SegmentSpec((frame,), (td1,), frame_period_ticks=10)
problem = Problem(
    segments=(seg,),
    exposure_ticks=1,
    light_a=LightSpec(duration_lo_ticks=2, duration_hi_ticks=2),
    light_b=LightSpec(duration_lo_ticks=1, duration_hi_ticks=2),
    horizon_lo_ticks=0,
    horizon_hi_ticks=9,
)
result = solve(problem)
print(result.describe())
for relation in (
    Relation.A_BEFORE_B,
    Relation.SIMULTANEOUS,
    Relation.A_AFTER_B,
):
    if relation in result.witnesses:
        print("=" * 60)
        print(result.witnesses[relation].render_text())
