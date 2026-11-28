"""从装箱方案恢复快照，并对方案做独立合法性校验。

恢复语义：快照的块顺序来自 ``PackingPlan.manifest``；对每个块按
``block_encoding`` 找到编码，差分块沿父链依次读取，直到完整编码，
读取到的差分层数即恢复该块的读取代价。本模块不重建真实数据，而是
产出确定性的块摘要与顺序，供冷归档清单核对。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import (
    DELTA,
    Encoding,
    InfeasiblePlanError,
    PackingPlan,
    PlanRequest,
)


@dataclass(frozen=True)
class RestoredBlock:
    """单个块引用的恢复轨迹。

    Attributes:
        block: 目标块摘要。
        chain: 从目标块编码到完整编码依次读取的编码编号序列，
            长度为 ``delta_depth + 1``，末位是完整编码。
        delta_depth: 依次读取的差分层数。
    """

    block: str
    chain: tuple[int, ...]
    delta_depth: int


@dataclass(frozen=True)
class RestoredSnapshot:
    """一个快照的恢复结果：块摘要与顺序与原快照完全一致。"""

    snapshot_id: str
    blocks: tuple[RestoredBlock, ...]

    @property
    def block_digests(self) -> tuple[str, ...]:
        return tuple(item.block for item in self.blocks)


def _build_chain(
    block: str,
    plan: PackingPlan,
    by_encoding_id: dict[int, Encoding],
) -> tuple[int, ...]:
    """沿父链收集读取的编码编号，校验闭包、环与深度上限。"""
    if block not in plan.block_encoding:
        raise InfeasiblePlanError(f"块 {block!r} 不在装箱闭包内")
    chain: list[int] = []
    seen = {block}
    walk = block
    while True:
        enc_id = plan.block_encoding[walk]
        enc = by_encoding_id.get(enc_id)
        if enc is None:
            raise InfeasiblePlanError(f"编码 {enc_id} 不在编码目录中")
        if enc.block != walk:
            raise InfeasiblePlanError(
                f"编码 {enc_id} 表示的块是 {enc.block!r}，"
                f"不能用于恢复 {walk!r}"
            )
        chain.append(enc_id)
        if enc.kind != DELTA:
            break
        parent = enc.parent
        assert parent is not None
        if parent in seen:
            raise InfeasiblePlanError(
                f"恢复 {block!r} 时在 {parent!r} 处遇到依赖环"
            )
        if parent not in plan.block_encoding:
            raise InfeasiblePlanError(
                f"恢复 {block!r} 时父块 {parent!r} 未装箱，闭包不完整"
            )
        seen.add(parent)
        walk = parent
    depth = len(chain) - 1
    if depth > plan.max_delta_depth:
        raise InfeasiblePlanError(
            f"恢复 {block!r} 需读取 {depth} 层差分，"
            f"超过上限 {plan.max_delta_depth}"
        )
    return tuple(chain)


def restore_snapshot(
    snapshot_id: str,
    plan: PackingPlan,
    request: PlanRequest,
) -> RestoredSnapshot:
    """按方案恢复单个快照的块摘要、顺序与每条恢复链。"""
    if snapshot_id not in plan.manifest:
        raise InfeasiblePlanError(f"快照 {snapshot_id!r} 不在装箱清单中")
    by_encoding_id = {e.encoding_id: e for e in request.encodings}
    restored: list[RestoredBlock] = []
    for block in plan.manifest[snapshot_id]:
        chain = _build_chain(block, plan, by_encoding_id)
        restored.append(RestoredBlock(
            block=block,
            chain=chain,
            delta_depth=len(chain) - 1,
        ))
    return RestoredSnapshot(snapshot_id, tuple(restored))


def verify_plan(plan: PackingPlan, request: PlanRequest) -> dict[str, int]:
    """对方案做端到端校验。

    检查项：

    * 选中编号集合与块映射一致，总字节等于选中编码体积之和；
    * 每个选中快照都能恢复，恢复出的块摘要与顺序与原快照相同；
    * 所有恢复链闭包完整、无环、差分层数不超限；
    * 未装箱任何需求块之外的多余块（闭包最小覆盖意义下的自洽）。

    Returns:
        块摘要到差分层数的映射，便于测试断言。
    """
    by_encoding_id = {e.encoding_id: e for e in request.encodings}

    chosen = tuple(sorted(plan.chosen_encoding_ids))
    if chosen != tuple(sorted(plan.block_encoding.values())):
        raise InfeasiblePlanError("选中编号集合与块映射不一致")
    if plan.total_bytes != sum(by_encoding_id[i].size for i in chosen):
        raise InfeasiblePlanError("总字节与选中编码体积之和不符")

    required: set[str] = set()
    original_order: dict[str, tuple[str, ...]] = {}
    for snap in request.snapshots:
        if snap.snapshot_id in request.selected_snapshot_ids:
            original_order[snap.snapshot_id] = snap.blocks
            required.update(snap.blocks)
    if set(original_order) != set(plan.manifest):
        raise InfeasiblePlanError("清单中的快照集合与请求不符")

    # 先对全部装箱块统一做链校验，长度字典覆盖共享祖先等所有装箱块
    lengths = plan.chain_lengths(request.encodings)
    if any(d > plan.max_delta_depth for d in lengths.values()):
        raise InfeasiblePlanError("存在超出深度上限的恢复链")

    for sid, order in original_order.items():
        if plan.manifest[sid] != order:
            raise InfeasiblePlanError(f"快照 {sid!r} 清单顺序与原快照不符")
        restored = restore_snapshot(sid, plan, request)
        if restored.block_digests != order:
            raise InfeasiblePlanError(
                f"快照 {sid!r} 恢复出的块摘要/顺序与原快照不一致"
            )
        for item in restored.blocks:
            if lengths[item.block] != item.delta_depth:
                raise InfeasiblePlanError(
                    f"快照 {sid!r} 的块 {item.block!r} 链长统计不一致"
                )

    if not required.issubset(plan.block_encoding):
        raise InfeasiblePlanError("缺少需求块的编码")
    # 装箱块必须都可从需求块沿父链到达（没有夹带无关块）
    reachable: set[str] = set()
    stack = list(required)
    while stack:
        block = stack.pop()
        if block in reachable:
            continue
        reachable.add(block)
        enc = by_encoding_id[plan.block_encoding[block]]
        if enc.kind == DELTA:
            stack.append(enc.parent)  # type: ignore[arg-type]
    if set(plan.block_encoding) != reachable:
        raise InfeasiblePlanError("方案包含闭包不可达的多余块")
    return lengths
