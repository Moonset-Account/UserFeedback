"""线性化搜索。

状态空间：(已执行集合 mask, 已忽略的未返回集合 ignored, 各队列内容)。
约束传播：pred[i] 为所有“返回事件早于 i 的调用事件”的调用位掩码；
pred[i] 的位全部进入 mask 时 i 才允许执行。未返回调用额外允许被永久忽略。

队列内部按消息身份（Message）追踪，但观测只约束消息值，因此记忆化键中的
队列状态按“值序列”规范化：值相同、身份不同的消息在搜索中等价，不会丢失
任何可行解信息；找到计划后再从具体初始状态重放，恢复真实身份移动。
"""

from __future__ import annotations

from typing import Optional

from .model import Message, Operation, QueueSpec, Step


class SearchBudgetExceeded(RuntimeError):
    """访问的搜索状态数超过预算，无法在预算内给出结论。"""


# 具体状态：每个队列是一个 Message 元组（队首在前）
ConcreteState = tuple[tuple[Message, ...], ...]
# 规范化状态：每个队列是一个值元组
CanonicalState = tuple[tuple[object, ...], ...]


def initial_state(queues: tuple[QueueSpec, ...]) -> ConcreteState:
    return tuple(q.initial for q in queues)


def _canonical(state: ConcreteState) -> CanonicalState:
    return tuple(tuple(m.value for m in q) for q in state)


def apply_enqueue(
    state: ConcreteState, q_idx: int, message: Message, capacity: int
) -> Optional[tuple[ConcreteState, object]]:
    q = state[q_idx]
    if len(q) >= capacity:
        return state, "full"
    new_q = q + (message,)
    new_state = list(state)
    new_state[q_idx] = new_q
    return tuple(new_state), True


def apply_dequeue(
    state: ConcreteState, q_idx: int
) -> tuple[ConcreteState, object]:
    q = state[q_idx]
    if not q:
        return state, "empty"
    head, new_q = q[0], q[1:]
    new_state = list(state)
    new_state[q_idx] = new_q
    return tuple(new_state), head


def apply_transfer(
    state: ConcreteState,
    src_idx: int,
    dst_idx: int,
    dst_capacity: int,
) -> tuple[ConcreteState, object]:
    src, dst = state[src_idx], state[dst_idx]
    if not src:
        return state, "empty"
    if len(dst) >= dst_capacity:
        return state, "full"
    head, new_src = src[0], src[1:]
    new_dst = dst + (head,)
    new_state = list(state)
    new_state[src_idx] = new_src
    new_state[dst_idx] = new_dst
    return tuple(new_state), True


def _apply(
    op: Operation,
    state: ConcreteState,
    q_index: dict[str, int],
    capacities: tuple[int, ...],
) -> tuple[ConcreteState, object]:
    if op.op_kind == "enqueue":
        idx = q_index[op.queue]
        out = apply_enqueue(state, idx, op.message, capacities[idx])
        assert out is not None
        return out
    if op.op_kind == "dequeue":
        return apply_dequeue(state, q_index[op.queue])
    return apply_transfer(
        state,
        q_index[op.source],
        q_index[op.destination],
        capacities[q_index[op.destination]],
    )


def _result_matches(op: Operation, result: object) -> bool:
    if op.pending:
        return True  # 未返回调用没有观测，任何结果都允许
    if op.op_kind == "dequeue":
        if op.observed == "empty":
            return result == "empty"
        if result == "empty":
            return False
        return result.value == op.observed  # type: ignore[union-attr]
    return result == op.observed


def predecessor_masks(
    operations: tuple[Operation, ...],
) -> tuple[int, ...]:
    """pred[i]（位掩码）：返回位置严格小于 i 的调用位置的所有调用。"""
    n = len(operations)
    pred: list[int] = [0 for _ in range(n)]
    for i, op_i in enumerate(operations):
        mask = 0
        for j, op_j in enumerate(operations):
            if (
                not op_j.pending
                and op_j.return_position < op_i.call_position
            ):
                mask |= 1 << j
        pred[i] = mask
    return tuple(pred)


def solve(
    queues: tuple[QueueSpec, ...],
    operations: tuple[Operation, ...],
    budget: int = 2_000_000,
) -> Optional[tuple[tuple[int, ...], frozenset[int]]]:
    """搜索一个与观测一致的线性化。

    成功返回 (按执行顺序的操作下标元组, 被忽略的未返回操作下标集合)；
    不存在可行解释时返回 None；超出预算抛出 SearchBudgetExceeded。
    """
    n = len(operations)
    q_index = {q.name: i for i, q in enumerate(queues)}
    capacities = tuple(q.capacity for q in queues)
    pred = predecessor_masks(operations)
    mandatory = 0
    for i, op in enumerate(operations):
        if not op.pending:
            mandatory |= 1 << i

    root_state = initial_state(queues)
    root_key = (0, 0, _canonical(root_state))
    parent: dict[
        tuple[int, int, CanonicalState],
        tuple[tuple[int, int, CanonicalState], int, str],
    ] = {}
    seen: set[tuple[int, int, CanonicalState]] = {root_key}
    stack: list[tuple[int, int, ConcreteState]] = [
        (0, 0, root_state)
    ]
    visited = 0

    while stack:
        mask, ignored, state = stack.pop()
        visited += 1
        if visited > budget:
            raise SearchBudgetExceeded(
                f"搜索状态数超过预算 {budget}，无法在预算内判定"
            )

        if mandatory & ~mask == 0:  # 所有已返回调用都已解释
            # 尚未处理的未返回调用一律视为忽略
            pending_bits = 0
            for i, op in enumerate(operations):
                if op.pending:
                    pending_bits |= 1 << i
            final_ignored = ignored | (pending_bits & ~mask)
            plan: list[int] = []
            key = (mask, ignored, _canonical(state))
            while key in parent:
                pkey, idx, kind = parent[key]
                if kind == "exec":
                    plan.append(idx)
                key = pkey
            plan.reverse()
            return tuple(plan), _bits(final_ignored)

        remaining = [
            i
            for i in range(n)
            if not ((mask >> i) & 1) and not ((ignored >> i) & 1)
        ]
        for i in remaining:
            if pred[i] & ~mask:
                continue
            op = operations[i]

            # 分支一：把该调用原子地排在当前位置执行
            new_state, result = _apply(op, state, q_index, capacities)
            if not _result_matches(op, result):
                continue
            new_mask = mask | (1 << i)
            new_key = (new_mask, ignored, _canonical(new_state))
            if new_key not in seen:
                seen.add(new_key)
                parent[new_key] = (
                    (mask, ignored, _canonical(state)),
                    i,
                    "exec",
                )
                stack.append((new_mask, ignored, new_state))

            # 分支二：未返回调用可以被忽略（已返回调用必须解释）
            if op.pending:
                new_ignored = ignored | (1 << i)
                skip_key = (mask, new_ignored, _canonical(state))
                if skip_key not in seen:
                    seen.add(skip_key)
                    parent[skip_key] = (
                        (mask, ignored, _canonical(state)),
                        i,
                        "ignore",
                    )
                    stack.append((mask, new_ignored, state))

    return None


def _bits(mask: int) -> frozenset[int]:
    return frozenset(
        i for i in range(mask.bit_length()) if (mask >> i) & 1
    )


def replay(
    queues: tuple[QueueSpec, ...],
    operations: tuple[Operation, ...],
    plan: tuple[int, ...],
) -> tuple[Step, ...]:
    """从具体初始状态按计划逐步重放，生成带队列快照的执行步骤，并复核观测。"""
    q_index = {q.name: i for i, q in enumerate(queues)}
    capacities = tuple(q.capacity for q in queues)
    names = tuple(q.name for q in queues)
    state = initial_state(queues)
    steps: list[Step] = []

    for step_no, idx in enumerate(plan, start=1):
        op = operations[idx]
        new_state, result = _apply(op, state, q_index, capacities)

        if op.op_kind == "dequeue":
            shown = "empty" if result == "empty" else result.value  # type: ignore[union-attr]
        else:
            shown = result
        if not op.pending and shown != op.observed:
            raise AssertionError(
                f"重放与观测不符：{op.describe()} 得到 {shown!r}，"
                f"观测为 {op.observed!r}"
            )

        state = new_state
        snapshot = {
            names[i]: tuple(m.value for m in state[i])
            for i in range(len(queues))
        }
        steps.append(
            Step(
                index=step_no,
                op_id=op.op_id,
                description=op.describe(),
                result=shown,
                queues_after=snapshot,
            )
        )
    return tuple(steps)
