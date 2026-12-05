"""独立复核工具。

本模块不依赖 :mod:`printer_match.matcher` 的搜索过程，只拿保全包中的原始
事件表（行号 -> 累计步数）对匹配器给出的每个候选解做独立重算，便于调查员
核对结论、也便于在测试中交叉验证算法没有自说自话。
"""

from __future__ import annotations

from fractions import Fraction

from .matcher import MatchResult, SessionMatch, _as_fraction
from .model import PrintSession, ReceiptEvidence


def verify_match(
    match: SessionMatch,
    session: PrintSession,
    evidence: ReceiptEvidence,
) -> list[dict]:
    """对单个候选解做独立复核，返回逐条约束的复核记录。

    复核内容：

    1. 解中每个行号确实存在于会话，且记录的累计步数与原始事件表一致；
    2. 标记自上而下对应事件的累计步数严格递增（顺序判据）；
    3. 解采用的步距落在调查员给定区间与解自身的可行区间内；
    4. 每条两端都已放置的间距约束满足
       ``纸面距离 == (右累计步数 - 左累计步数) * 步距``（残差为 0）。

    任何一项不满足都会在对应记录的 ``ok`` 字段标 ``False`` 并给出原因。
    """
    line_to_steps = session.line_to_steps
    step_min = _as_fraction(evidence.step_min)
    step_max = _as_fraction(evidence.step_max)
    records: list[dict] = []

    # 1. 行号与累计步数必须能在原始事件表中对上。
    for assignment in match.assignments:
        if assignment.line not in line_to_steps:
            records.append(
                {
                    "kind": "line_exists",
                    "ok": False,
                    "detail": f"行 {assignment.line} 不在会话 {session.session_id} 中",
                }
            )
        elif line_to_steps[assignment.line] != assignment.steps:
            records.append(
                {
                    "kind": "steps_consistency",
                    "ok": False,
                    "detail": (
                        f"行 {assignment.line} 的累计步数 {assignment.steps} "
                        f"与原始记录 {line_to_steps[assignment.line]} 不一致"
                    ),
                }
            )
        else:
            records.append(
                {
                    "kind": "line_exists",
                    "ok": True,
                    "detail": f"行 {assignment.line} -> 累计 {assignment.steps} 步",
                }
            )

    # 2. 纸面顺序：累计步数严格递增。
    steps_in_order = [a.steps for a in match.assignments]
    records.append(
        {
            "kind": "physical_order",
            "ok": all(
                later > earlier
                for earlier, later in zip(steps_in_order, steps_in_order[1:])
            ),
            "detail": f"标记对应累计步数序列：{steps_in_order}",
        }
    )

    # 3. 步距区间。
    step = match.step_per_move
    records.append(
        {
            "kind": "step_range",
            "ok": (
                step_min <= step <= step_max
                and match.feasible_step_min <= step <= match.feasible_step_max
            ),
            "detail": (
                f"采用步距 {step}，给定区间 [{step_min}, {step_max}]，"
                f"解可行区间 [{match.feasible_step_min}, "
                f"{match.feasible_step_max}]"
            ),
        }
    )

    # 4. 逐约束独立复算距离。
    placed = {a.marker_id: a for a in match.assignments}
    for constraint in evidence.constraints:
        left_id = evidence.markers[constraint.left].marker_id
        right_id = evidence.markers[constraint.right].marker_id
        if left_id not in placed or right_id not in placed:
            records.append(
                {
                    "kind": "constraint_skipped",
                    "ok": True,
                    "detail": f"约束 {left_id}->{right_id} 因标记跳过而失效",
                }
            )
            continue
        left = placed[left_id]
        right = placed[right_id]
        recomputed = Fraction(
            right.steps - left.steps
        ) * step
        expected = _as_fraction(constraint.distance)
        records.append(
            {
                "kind": "constraint_distance",
                "ok": recomputed == expected,
                "detail": (
                    f"{left_id}(行{left.line}) -> {right_id}(行{right.line})："
                    f"({right.steps}-{left.steps}) * {step} = "
                    f"{recomputed}，纸面距离 {expected}"
                ),
            }
        )
    return records


def verify_result(
    result: MatchResult,
    sessions: list[PrintSession],
    evidence: ReceiptEvidence,
) -> dict[str, list[dict]]:
    """对 :class:`MatchResult` 中的全部候选解做独立复核。"""
    sessions_by_id = {session.session_id: session for session in sessions}
    return {
        match.session_id
        + "#"
        + ",".join(str(a.line) for a in match.assignments): verify_match(
            match, sessions_by_id[match.session_id], evidence
        )
        for match in result.sessions
    }


def all_records_pass(records: list[dict]) -> bool:
    """``True`` 当且仅当复核记录中没有任何失败项。"""
    return all(record["ok"] for record in records)
