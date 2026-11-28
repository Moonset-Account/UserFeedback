"""最小字节合法编码闭包的精确规划器。

搜索空间
========
每个被闭包触及的块要么选一种完整编码（闭包在此终止），要么选一种
差分编码（把父块也纳入闭包）。规划器从所有选中快照引用的块出发，
深度优先展开闭包：

* 差分链读取的差分层数不得超过 ``max_delta_depth``；
* 父块在编码目录中不存在、或恢复链成环的分支在赋值点即剪掉——
  此时回溯并尝试同一批块的其他（可拆开的）编码；
* 完整合法性（闭包、无环、链长上限）在每个完整赋值的叶子上用
  :meth:`PackingPlan.chain_lengths` 独立复核；
* 同总字节时，取「选中编码编号升序序列」字典序最小的方案。

搜索是穷举且带回溯的，因此结果是精确最优；小例可由
:mod:`backup_pack.bruteforce` 独立枚举回算体积交叉验证。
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
    """按快照选择顺序、块首次出现顺序收集需求块（去重，确定性顺序）。"""
    by_id = {s.snapshot_id: s for s in request.snapshots}
    ordered: list[str] = []
    seen: set[str] = set()
    for sid in request.selected_snapshot_ids:
        for block in by_id[sid].blocks:
            if block not in seen:
                seen.add(block)
                ordered.append(block)
    return ordered


def _assigned_chain_has_cycle(
    block: str,
    enc: Encoding,
    assignment: dict[str, Encoding],
    known_blocks: set[str],
) -> bool:
    """在已赋值的父链上检测环与悬空父块（未赋值部分留给叶子复核）。"""
    if enc.kind != DELTA:
        return False
    parent = enc.parent
    assert parent is not None
    if parent not in known_blocks:
        return True
    seen = {block}
    walk = parent
    while walk in assignment:
        if walk in seen:
            return True
        seen.add(walk)
        current = assignment[walk]
        if current.kind != DELTA:
            return False
        walk = current.parent  # type: ignore[assignment]
        if walk not in known_blocks:
            return True
    return False


def plan_packing(request: PlanRequest) -> PackingPlan:
    """求满足请求的最小总字节合法编码闭包。

    Returns:
        :class:`PackingPlan`，含选中编码、总字节、块到编码的映射与
        快照清单。

    Raises:
        InfeasiblePlanError: 没有任何满足深度限制且闭包无环的方案。
    """
    by_block: dict[str, list[Encoding]] = {}
    for enc in request.encodings:
        by_block.setdefault(enc.block, []).append(enc)
    for options in by_block.values():
        options.sort(key=lambda e: e.encoding_id)

    known_blocks = set(by_block)
    required = _required_blocks(request)
    depth_limit = request.max_delta_depth

    assignment: dict[str, Encoding] = {}
    total_cost = 0

    best_cost: Optional[int] = None
    best_key: Optional[tuple[int, ...]] = None
    best_assignment: Optional[dict[str, Encoding]] = None

    def current_key() -> tuple[int, ...]:
        return tuple(sorted(e.encoding_id for e in assignment.values()))

    def evaluate_leaf() -> None:
        """完整赋值后独立复核闭包/环/深度，并按价格与决胜键更新最优。"""
        nonlocal best_cost, best_key, best_assignment
        # 构造临时方案做链校验：所有 pending 父块此刻均已赋值
        candidate = PackingPlan(
            chosen_encoding_ids=current_key(),
            total_bytes=total_cost,
            block_encoding={b: e.encoding_id for b, e in assignment.items()},
            manifest={},
            max_delta_depth=depth_limit,
        )
        try:
            lengths = candidate.chain_lengths(request.encodings)
        except InfeasiblePlanError:
            return  # 闭包不完整或成环（含跨未赋值块形成的环）
        if any(d > depth_limit for d in lengths.values()):
            return
        key = candidate.chosen_encoding_ids
        if (
            best_cost is None
            or total_cost < best_cost
            or (total_cost == best_cost and key < best_key)  # type: ignore[operator]
        ):
            best_cost = total_cost
            best_key = key
            best_assignment = dict(assignment)

    def dfs(pending: list[str]) -> None:
        nonlocal total_cost

        # 下界剪枝：只在严格更贵时剪，保证同价方案仍能参与决胜比较
        if best_cost is not None and total_cost > best_cost:
            return

        if not pending:
            evaluate_leaf()
            return

        block = pending[-1]
        if block in assignment:
            dfs(pending[:-1])
            return

        if block not in by_block:
            return  # 无任何可用编码（正常情况下请求校验已拦截，防御处理）

        for enc in by_block[block]:
            if _assigned_chain_has_cycle(block, enc, assignment, known_blocks):
                continue  # 环/悬空父块：尝试可拆开的替代编码

            assignment[block] = enc
            total_cost += enc.size

            next_pending = pending[:-1]
            if enc.kind == DELTA:
                parent = enc.parent
                assert parent is not None
                if parent not in assignment and parent not in next_pending:
                    next_pending.append(parent)

            dfs(next_pending)

            total_cost -= enc.size
            del assignment[block]

    dfs(required)

    if best_assignment is None:
        raise InfeasiblePlanError(
            "不存在满足深度限制的无环完整编码闭包"
        )

    by_id = {e.encoding_id: e for e in request.encodings}
    manifest = {
        sid: next(s.blocks for s in request.snapshots
                  if s.snapshot_id == sid)
        for sid in request.selected_snapshot_ids
    }
    plan = PackingPlan(
        chosen_encoding_ids=tuple(sorted(
            e.encoding_id for e in best_assignment.values()
        )),
        total_bytes=best_cost,  # type: ignore[arg-type]
        block_encoding={b: e.encoding_id
                        for b, e in best_assignment.items()},
        manifest=manifest,
        max_delta_depth=depth_limit,
    )
    # 终检：闭包完整、无环、深度受限
    lengths = plan.chain_lengths(by_id.values())
    if any(d > depth_limit for d in lengths.values()):
        raise InfeasiblePlanError("内部错误：最终方案超出深度限制")
    return plan
