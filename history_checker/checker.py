"""录像检查入口：判定整段录像是否可解释，并定位最早不可解释前缀。"""

from __future__ import annotations

from .model import Explainable, Operation, Recording, Unexplainable
from .search import SearchBudgetExceeded, replay, solve

__all__ = ["check_recording", "SearchBudgetExceeded"]


def _prefix_operations(
    operations: tuple[Operation, ...], up_to_position: int
) -> tuple[Operation, ...]:
    return tuple(
        op for op in operations if op.call_position <= up_to_position
    )


def check_recording(
    recording: Recording, budget: int = 2_000_000
) -> Explainable | Unexplainable:
    """检查一份录像。

    按全局事件时间轴逐个处理事件；每遇到一个返回事件，就对当前记录前缀
    （所有调用位置不超过该事件的调用）做一次完整可满足性搜索。第一个搜索
    失败的前缀即“最早无法解释的记录前缀”。

    返回 :class:`Explainable`（含满足观测的执行顺序与逐步队列内容）或
    :class:`Unexplainable`（含前缀规模与失败位置）。
    """
    events = recording.events_in_order()
    queues = recording.queues
    operations = recording.operations

    checked_events = 0
    for position, kind, op in events:
        if kind != "return":
            continue
        checked_events += 1
        prefix_ops = _prefix_operations(operations, position)
        outcome = solve(queues, prefix_ops, budget=budget)
        if outcome is None:
            return Unexplainable(
                prefix_size=len(prefix_ops),
                failed_at_event_position=position,
                failed_op_id=op.op_id,
                reason=(
                    f"截至事件位置 {position}（调用 {op.op_id!r} 返回，"
                    f"观测 {op.observed!r}），不存在满足实时先后约束与"
                    f"全部返回观测的原子执行顺序"
                ),
                checked_events=checked_events,
            )

    # 全部事件处理完毕仍可行：对完整录像求解并重放
    final = solve(queues, operations, budget=budget)
    assert final is not None  # 最后一个前缀即完整录像，前面已验证可行
    plan, ignored = final
    steps = replay(queues, operations, plan)
    linearization = tuple(operations[i].op_id for i in plan)
    ignored_pending = tuple(
        operations[i].op_id for i in sorted(ignored)
    )
    return Explainable(
        linearization=linearization,
        steps=steps,
        ignored_pending=ignored_pending,
        prefix_size=len(operations),
    )
