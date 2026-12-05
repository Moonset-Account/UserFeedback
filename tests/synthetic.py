"""测试用合成保全数据构造器（全部本地生成，无真实设备数据）。"""

from __future__ import annotations

from printer_match.model import (
    DistanceConstraint,
    Marker,
    PrintEvent,
    PrintSession,
    ReceiptEvidence,
)


def make_events(steps_by_line: dict[int, int]) -> tuple[PrintEvent, ...]:
    """按 ``{行号: 累计步数}`` 生成打点事件（行号会排序）。"""
    return tuple(
        PrintEvent(line=line, steps=steps)
        for line, steps in sorted(steps_by_line.items())
    )


def make_session(
    session_id: str, steps_by_line: dict[int, int]
) -> PrintSession:
    return PrintSession(
        session_id=session_id,
        events=make_events(steps_by_line),
    )


def make_evidence(
    marker_ids: list[str],
    pairs: list[tuple[int, int, float]],
    step_min: float,
    step_max: float,
    required: list[bool] | None = None,
) -> ReceiptEvidence:
    """生成小票证据。

    Args:
        marker_ids: 自上而下的标记 ID。
        pairs: ``(左标记下标, 右标记下标, 纸面距离)`` 约束列表。
        step_min/step_max: 全纸共用每步位移的允许区间。
        required: 各标记是否必选，默认全部必选。
    """
    if required is None:
        required = [True] * len(marker_ids)
    return ReceiptEvidence(
        markers=tuple(
            Marker(marker_id=marker_id, required=is_required)
            for marker_id, is_required in zip(marker_ids, required)
        ),
        constraints=tuple(
            DistanceConstraint(left=left, right=right, distance=distance)
            for left, right, distance in pairs
        ),
        step_min=step_min,
        step_max=step_max,
    )


def linear_session(
    session_id: str, step_per_line: int, line_count: int, start_steps: int = 0
) -> PrintSession:
    """生成单调进纸的会话：每行走 ``step_per_line`` 步。"""
    return make_session(
        session_id,
        {
            line: start_steps + line * step_per_line
            for line in range(1, line_count + 1)
        },
    )
