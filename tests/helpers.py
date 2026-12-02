"""测试辅助：独立于求解器的线性化重放校验。"""

from history_checker.model import Message, Operation, QueueSpec, Step


def make_state(queues: tuple[QueueSpec, ...]) -> list[list[Message]]:
    return [list(q.initial) for q in queues]


def independent_apply(
    op: Operation,
    state: list[list[Message]],
    q_index: dict[str, int],
    capacities: dict[str, int],
):
    """独立实现的一步原子执行，返回 (成功标志, 结果)。"""
    if op.op_kind == "enqueue":
        q = state[q_index[op.queue]]
        if len(q) >= capacities[op.queue]:
            return False, "full"
        q.append(op.message)
        return True, True

    if op.op_kind == "dequeue":
        q = state[q_index[op.queue]]
        if not q:
            return False, "empty"
        head = q.pop(0)
        return True, head.value

    src = state[q_index[op.source]]
    dst = state[q_index[op.destination]]
    if not src:
        return False, "empty"
    if len(dst) >= capacities[op.destination]:
        return False, "full"
    dst.append(src.pop(0))
    return True, True


def verify_plan(
    queues: tuple[QueueSpec, ...],
    operations: tuple[Operation, ...],
    plan_ids: tuple,
    steps: tuple[Step, ...],
    ignored_ids: tuple = (),
) -> None:
    """独立校验：顺序合法、实时约束满足、观测匹配、快照正确。"""
    q_index = {q.name: i for i, q in enumerate(queues)}
    capacities = {q.name: q.capacity for q in queues}
    by_id = {op.op_id: op for op in operations}
    state = make_state(queues)

    # 计划覆盖：所有已返回调用必须出现，未返回调用要么出现要么被忽略
    plan_set = set(plan_ids)
    ignore_set = set(ignored_ids)
    for op in operations:
        if not op.pending:
            assert op.op_id in plan_set, f"已返回调用 {op.op_id!r} 未被解释"
        else:
            assert op.op_id in plan_set or op.op_id in ignore_set
    assert plan_set.isdisjoint(ignore_set)
    assert len(plan_set) == len(plan_ids), "线性化中存在重复调用"

    # 实时偏序：A 返回早于 B 调用 => A 必须在 B 前面
    position_in_plan = {op_id: i for i, op_id in enumerate(plan_ids)}
    for a in operations:
        if a.pending or a.op_id not in position_in_plan:
            continue
        for b in operations:
            if b.op_id not in position_in_plan:
                continue
            if a.return_position < b.call_position:
                assert position_in_plan[a.op_id] < position_in_plan[b.op_id], (
                    f"实时约束被违反：{a.op_id!r} 必须先于 {b.op_id!r}"
                )

    assert len(steps) == len(plan_ids)
    for step_no, (op_id, step) in enumerate(zip(plan_ids, steps), start=1):
        op = by_id[op_id]
        _, result = independent_apply(op, state, q_index, capacities)

        shown = result
        if not op.pending:
            assert shown == op.observed, (
                f"{op.op_id!r} 观测不匹配：重放 {shown!r} vs 记录 {op.observed!r}"
            )
        assert step.index == step_no
        assert step.op_id == op_id
        assert step.result == shown
        # 快照与独立状态逐队列一致
        for q in queues:
            assert step.queues_after[q.name] == tuple(
                m.value for m in state[q_index[q.name]]
            )
