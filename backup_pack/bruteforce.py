"""显式枚举所有编码组合，独立回算体积与合法性。

与 :mod:`backup_pack.planner` 的深度优先闭包搜索不同，本模块用最朴素
的方式穷举：从需求块出发递归展开，每当某块选定一种差分编码就把其父
块加入待赋值集合，对每个块的可选编码做笛卡尔积枚举，逐组合检查：

1. 每个需求块都有赋值；
2. 差分编码的父块也在赋值集合内（闭包完整，未被选中的边不引入块）；
3. 沿父链不出现依赖环；
4. 每条恢复链的差分层数不超过 ``max_delta_depth``。

组合数随块数指数增长，只适合小例；它不共享规划器的搜索代码，
因此可以作为独立基准断言规划器的最优性与决胜规则。
"""

from __future__ import annotations

from typing import Optional

from .model import (
    DELTA,
    Encoding,
    InfeasiblePlanError,
    PackingPlan,
    PlanRequest,
)


def _required_blocks(request: PlanRequest) -> list[str]:
    by_id = {s.snapshot_id: s for s in request.snapshots}
    ordered: list[str] = []
    seen: set[str] = set()
    for sid in request.selected_snapshot_ids:
        for block in by_id[sid].blocks:
            if block not in seen:
                seen.add(block)
                ordered.append(block)
    return ordered


def _is_feasible(
    assignment: dict[str, Encoding],
    required: set[str],
    depth_limit: int,
    known_blocks: set[str],
) -> Optional[int]:
    """检查一个完整赋值；合法时返回总字节，否则返回 None。"""
    if not required.issubset(assignment):
        return None
    total = 0
    for block, enc in assignment.items():
        total += enc.size
        seen = {block}
        walk_enc = enc
        depth = 0
        while walk_enc.kind == DELTA:
            depth += 1
            if depth > depth_limit:
                return None
            parent = walk_enc.parent
            assert parent is not None
            if parent not in known_blocks:
                return None  # 悬空父块
            if parent in seen or parent not in assignment:
                return None  # 成环或闭包不完整
            seen.add(parent)
            walk_enc = assignment[parent]
    return total


def brute_force_plan(request: PlanRequest) -> PackingPlan:
    """枚举全部编码组合求最优，语义与 :func:`plan_packing` 完全一致。

    Raises:
        InfeasiblePlanError: 枚举不到任何合法组合。
    """
    by_block: dict[str, list[Encoding]] = {}
    for enc in request.encodings:
        by_block.setdefault(enc.block, []).append(enc)
    for options in by_block.values():
        options.sort(key=lambda e: e.encoding_id)

    known_blocks = set(by_block)
    required = _required_blocks(request)
    required_set = set(required)

    best_cost: Optional[int] = None
    best_key: Optional[tuple[int, ...]] = None
    best_assignment: Optional[dict[str, Encoding]] = None

    def enumerate_block(
        index: int,
        pending: list[str],
        assignment: dict[str, Encoding],
    ) -> None:
        nonlocal best_cost, best_key, best_assignment

        # 已在前面固定赋值的块跳过
        while index < len(pending) and pending[index] in assignment:
            index += 1

        if index == len(pending):
            cost = _is_feasible(
                assignment, required_set,
                request.max_delta_depth, known_blocks,
            )
            if cost is None:
                return
            key = tuple(sorted(e.encoding_id for e in assignment.values()))
            if (
                best_cost is None
                or cost < best_cost
                or (cost == best_cost and key < best_key)
            ):
                best_cost = cost
                best_key = key
                best_assignment = dict(assignment)
            return

        block = pending[index]
        if block not in by_block:
            return  # 无编码可用，该分支非法

        for enc in by_block[block]:
            assignment[block] = enc
            next_pending = pending
            if enc.kind == DELTA:
                parent = enc.parent
                assert parent is not None
                if parent not in assignment and parent not in next_pending:
                    next_pending = next_pending + [parent]
            enumerate_block(index + 1, next_pending, assignment)
            del assignment[block]

    enumerate_block(0, required, {})

    if best_assignment is None:
        raise InfeasiblePlanError(
            "显式枚举未找到满足深度限制的无环完整编码闭包"
        )

    manifest = {
        sid: next(s.blocks for s in request.snapshots
                  if s.snapshot_id == sid)
        for sid in request.selected_snapshot_ids
    }
    return PackingPlan(
        chosen_encoding_ids=tuple(sorted(
            e.encoding_id for e in best_assignment.values()
        )),
        total_bytes=best_cost,  # type: ignore[arg-type]
        block_encoding={b: e.encoding_id
                        for b, e in best_assignment.items()},
        manifest=manifest,
        max_delta_depth=request.max_delta_depth,
    )
