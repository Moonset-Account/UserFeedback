"""装箱规划器的数据模型与输入校验。

块（block）按内容寻址，用唯一的摘要字符串标识。每个块可被多种编码
（encoding）表示：

* 完整编码（full）：自包含，不依赖父块；
* 差分编码（delta）：只存放相对某个父块的差异，恢复时必须沿父链一直
  读到完整编码为止。

编码在全库范围内用唯一的整数编号 ``encoding_id`` 标识，同价决胜按
编号序列比较（见 :mod:`backup_pack.planner`）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

FULL = "full"
DELTA = "delta"


class InfeasiblePlanError(ValueError):
    """不存在满足深度限制与闭包要求的合法编码方案。"""


@dataclass(frozen=True)
class Encoding:
    """某一块的一种可选编码。

    Attributes:
        encoding_id: 全库唯一的非负整数编号，也是决胜比较的键。
        block: 该编码所表示的块摘要。
        kind: ``"full"`` 或 ``"delta"``。
        size: 编码字节数，非负整数。
        parent: 差分编码所依赖的父块摘要；完整编码为 ``None``。
    """

    encoding_id: int
    block: str
    kind: str
    size: int
    parent: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.encoding_id, int) or self.encoding_id < 0:
            raise ValueError("encoding_id 必须是非负整数")
        if not isinstance(self.block, str) or not self.block:
            raise ValueError("block 必须是非空字符串")
        if self.kind not in (FULL, DELTA):
            raise ValueError(f"kind 必须是 {FULL!r} 或 {DELTA!r}")
        if not isinstance(self.size, int) or self.size < 0:
            raise ValueError("size 必须是非负整数")
        if self.kind == FULL:
            if self.parent is not None:
                raise ValueError("完整编码不能声明父块")
        else:
            if not isinstance(self.parent, str) or not self.parent:
                raise ValueError("差分编码必须声明父块")
            if self.parent == self.block:
                raise ValueError("差分编码不能直接以自身为父块")


@dataclass(frozen=True)
class Snapshot:
    """一个快照：按顺序引用的块摘要序列（允许同一块重复出现）。"""

    snapshot_id: str
    blocks: tuple[str, ...]

    def __init__(self, snapshot_id: str, blocks) -> None:
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise ValueError("snapshot_id 必须是非空字符串")
        cleaned = tuple(blocks)
        for b in cleaned:
            if not isinstance(b, str) or not b:
                raise ValueError("块摘要必须是非空字符串")
        object.__setattr__(self, "snapshot_id", snapshot_id)
        object.__setattr__(self, "blocks", cleaned)


@dataclass(frozen=True)
class PlanRequest:
    """一次装箱请求。

    Attributes:
        encodings: 全库可用编码（编号必须唯一）。
        snapshots: 全部已知快照。
        selected_snapshot_ids: 本次要独立装箱的快照；其块都必须可恢复。
        max_delta_depth: 恢复任一块依次读取的差分层数上限。``0`` 表示
            只允许完整编码；长度为 ``k`` 的差分链读取 ``k`` 层差分。
    """

    encodings: tuple[Encoding, ...]
    snapshots: tuple[Snapshot, ...]
    selected_snapshot_ids: tuple[str, ...]
    max_delta_depth: int

    def __init__(self, encodings, snapshots, selected_snapshot_ids,
                 max_delta_depth: int) -> None:
        enc_tuple = tuple(encodings)
        snap_tuple = tuple(snapshots)
        sel_tuple = tuple(selected_snapshot_ids)

        if not isinstance(max_delta_depth, int) or max_delta_depth < 0:
            raise ValueError("max_delta_depth 必须是非负整数")

        seen_ids: set[int] = set()
        blocks: set[str] = set()
        for enc in enc_tuple:
            if enc.encoding_id in seen_ids:
                raise ValueError(f"编码编号重复: {enc.encoding_id}")
            seen_ids.add(enc.encoding_id)
            blocks.add(enc.block)

        known_snapshots: set[str] = set()
        for snap in snap_tuple:
            if snap.snapshot_id in known_snapshots:
                raise ValueError(f"快照编号重复: {snap.snapshot_id}")
            known_snapshots.add(snap.snapshot_id)
            for b in snap.blocks:
                if b not in blocks:
                    raise ValueError(
                        f"快照 {snap.snapshot_id!r} 引用了没有任何编码的块 {b!r}"
                    )

        for sid in sel_tuple:
            if sid not in known_snapshots:
                raise ValueError(f"选中的快照不存在: {sid!r}")
        if len(sel_tuple) != len(set(sel_tuple)):
            raise ValueError("选中的快照存在重复")

        object.__setattr__(self, "encodings", enc_tuple)
        object.__setattr__(self, "snapshots", snap_tuple)
        object.__setattr__(self, "selected_snapshot_ids", sel_tuple)
        object.__setattr__(self, "max_delta_depth", max_delta_depth)


@dataclass(frozen=True)
class PackingPlan:
    """一次合法装箱的结果。

    Attributes:
        chosen_encoding_ids: 选中编码的编号，按编号升序排列（去重）。
        total_bytes: 选中编码的字节之和。
        block_encoding: 每个被装箱块到其编码编号的映射。
        manifest: 每个选中快照到其原始块顺序的映射，恢复结果必须与之一致。
        max_delta_depth: 本方案实际满足的差分层数上限（取自请求）。
    """

    chosen_encoding_ids: tuple[int, ...]
    total_bytes: int
    block_encoding: dict[str, int]
    manifest: dict[str, tuple[str, ...]]
    max_delta_depth: int

    def chain_lengths(self, encodings) -> dict[str, int]:
        """返回每个装箱块恢复链上的差分层数，供校验与恢复使用。"""
        by_id = {e.encoding_id: e for e in encodings}
        lengths: dict[str, int] = {}
        for block, enc_id in self.block_encoding.items():
            enc = by_id[enc_id]
            depth = 0
            current = enc
            visiting = {block}
            while current.kind == DELTA:
                depth += 1
                parent_block = current.parent
                if parent_block not in self.block_encoding:
                    raise InfeasiblePlanError(
                        f"闭包不完整：块 {block!r} 的父块 {parent_block!r} 未装箱"
                    )
                if parent_block in visiting:
                    raise InfeasiblePlanError(
                        f"依赖环：{block!r} 的恢复链回到了 {parent_block!r}"
                    )
                visiting.add(parent_block)
                current = by_id[self.block_encoding[parent_block]]
            lengths[block] = depth
        return lengths
