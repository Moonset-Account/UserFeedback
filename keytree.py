"""前缀种子集合（prefix seed set）：固定宽度二进制编号的可遗忘读取密钥派生。

归档服务为每条固定宽度二进制编号的记录派生读取密钥：
从根种子出发，沿编号的比特位逐层用带不同标签的 HMAC 派生左右子种子，
叶种子再经一次带标签的 HMAC 得到该记录的读取密钥。

接到定点/闭区间遗忘请求后，只保留能覆盖其余叶的前缀子种子集合（可导出）。
导出物中任一节点都不覆盖已遗忘的叶；同批多次请求允许交叠。
两个同源保管点的导出物可合并：只保留两边都可读的编号，且不恢复已丢弃的祖先。
"""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

SEED_BYTES = 32

# 不同用途的派生使用不同标签，保证左右子种子与记录密钥相互独立。
_LABEL_LEFT = b"prefix-seed/left"
_LABEL_RIGHT = b"prefix-seed/right"
_LABEL_RECORD = b"prefix-seed/record"

Interval = Tuple[int, int]  # 闭区间 [lo, hi]


def _mac(key: bytes, msg: bytes) -> bytes:
    return hmac.new(key, msg, hashlib.sha256).digest()


def child_seed(seed: bytes, bit: int) -> bytes:
    """按比特方向派生子种子：0 用左标签，1 用右标签。"""
    if bit == 0:
        return _mac(seed, _LABEL_LEFT)
    if bit == 1:
        return _mac(seed, _LABEL_RIGHT)
    raise ValueError("bit must be 0 or 1")


def record_key_from_leaf(leaf_seed: bytes) -> bytes:
    """由叶种子派生记录读取密钥。"""
    return _mac(leaf_seed, _LABEL_RECORD)


def derive_seed(root_seed: bytes, prefix: int, depth: int) -> bytes:
    """从某个种子沿 prefix 的低 depth 位（从高位到低位）逐层派生。"""
    if depth < 0 or prefix < 0 or prefix >= (1 << depth if depth else 1):
        raise ValueError("prefix does not fit in depth bits")
    seed = root_seed
    for i in range(depth - 1, -1, -1):
        seed = child_seed(seed, (prefix >> i) & 1)
    return seed


# ---------------------------------------------------------------------------
# 区间工具（闭区间，排序且两两不交）
# ---------------------------------------------------------------------------

def _insert_interval(intervals: Sequence[Interval], lo: int, hi: int) -> List[Interval]:
    """插入闭区间并合并所有交叠或相邻的区间（同批请求允许交叠）。"""
    result: List[Interval] = []
    placed = False
    for a, b in intervals:
        if b + 1 < lo:
            result.append((a, b))
        elif hi + 1 < a:
            if not placed:
                result.append((lo, hi))
                placed = True
            result.append((a, b))
        else:  # 交叠或相邻，合并
            lo = min(lo, a)
            hi = max(hi, b)
    if not placed:
        result.append((lo, hi))
    return result


def _union(a: Sequence[Interval], b: Sequence[Interval]) -> List[Interval]:
    out: List[Interval] = list(a)
    for lo, hi in b:
        out = _insert_interval(out, lo, hi)
    return out


def _complement(intervals: Sequence[Interval], width: int) -> List[Interval]:
    """[0, 2**width) 内未被 intervals 覆盖的闭区间列表。"""
    free: List[Interval] = []
    cur = 0
    for lo, hi in intervals:
        if cur < lo:
            free.append((cur, lo - 1))
        cur = hi + 1
    top = (1 << width) - 1
    if cur <= top:
        free.append((cur, top))
    return free


def cover_interval(lo: int, hi: int, width: int) -> List[Tuple[int, int]]:
    """把闭区间 [lo, hi] 分解为最少的规范二进制前缀，返回 (depth, prefix) 列表。

    节点 (depth, prefix) 覆盖的叶区间为
    [prefix << (width - depth), (prefix + 1) << (width - depth) - 1]。
    单个区间的分解结果不超过 2*width 个节点，因此存储量取决于边界数。
    """
    if not (0 <= lo <= hi < (1 << width)):
        raise ValueError("interval out of range")
    nodes: List[Tuple[int, int]] = []
    while lo <= hi:
        # lo 处对齐允许的最大块
        align = (lo & (-lo)) if lo else (1 << width)
        block = 1
        while block < align and lo + 2 * block - 1 <= hi:
            block *= 2
        depth = width - (block.bit_length() - 1)
        nodes.append((depth, lo >> (width - depth)))
        lo += block
    return nodes


# ---------------------------------------------------------------------------
# 导出物：前缀种子集合
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Node:
    """一个前缀种子节点：depth 位前缀 prefix 及其种子。"""

    depth: int
    prefix: int
    seed: bytes

    def range(self, width: int) -> Interval:
        span = 1 << (width - self.depth)
        lo = self.prefix * span
        return lo, lo + span - 1

    def covers(self, rid: int, width: int) -> bool:
        lo, hi = self.range(width)
        return lo <= rid <= hi


class Export:
    """可导出的前缀种子集合：恰好覆盖所有未遗忘的编号。"""

    def __init__(self, width: int, nodes: Sequence[Node]):
        if width < 1:
            raise ValueError("width must be >= 1")
        self.width = width
        self.nodes: Tuple[Node, ...] = tuple(
            sorted(nodes, key=lambda n: (n.depth, n.prefix))
        )

    def __len__(self) -> int:
        return len(self.nodes)

    def _node_for(self, rid: int) -> Optional[Node]:
        for n in self.nodes:
            if n.covers(rid, self.width):
                return n
        return None

    def readable(self, rid: int) -> bool:
        """该编号是否仍可读（未被遗忘）。"""
        return self._node_for(rid) is not None

    def leaf_seed(self, rid: int) -> bytes:
        """由覆盖节点向下派生该编号的叶种子；已遗忘则抛 KeyError。"""
        if not (0 <= rid < (1 << self.width)):
            raise ValueError("record id out of range")
        node = self._node_for(rid)
        if node is None:
            raise KeyError(f"record {rid} has been forgotten")
        rest = self.width - node.depth
        suffix = rid & ((1 << rest) - 1) if rest else 0
        return derive_seed(node.seed, suffix, rest)

    def record_key(self, rid: int) -> bytes:
        """该编号记录的读取密钥；已遗忘则抛 KeyError。"""
        return record_key_from_leaf(self.leaf_seed(rid))

    def covered_intervals(self) -> List[Interval]:
        return sorted(n.range(self.width) for n in self.nodes)

    # -- 序列化（可导出） ---------------------------------------------------

    def to_dict(self) -> Dict:
        return {
            "width": self.width,
            "nodes": [
                {"depth": n.depth, "prefix": n.prefix, "seed": n.seed.hex()}
                for n in self.nodes
            ],
        }

    @classmethod
    def from_dict(cls, data: Dict) -> "Export":
        return cls(
            width=int(data["width"]),
            nodes=[
                Node(depth=int(d["depth"]), prefix=int(d["prefix"]),
                     seed=bytes.fromhex(d["seed"]))
                for d in data["nodes"]
            ],
        )


# ---------------------------------------------------------------------------
# 归档方：持有根种子，响应遗忘请求并产生导出物
# ---------------------------------------------------------------------------

class KeyArchive:
    """固定宽度编号空间的密钥归档。"""

    def __init__(self, width: int, root_seed: Optional[bytes] = None):
        if width < 1:
            raise ValueError("width must be >= 1")
        self.width = width
        self.root_seed = (
            root_seed if root_seed is not None else os.urandom(SEED_BYTES)
        )
        self._forgotten: List[Interval] = []  # 排序且两两不交的闭区间

    @property
    def forgotten(self) -> Tuple[Interval, ...]:
        return tuple(self._forgotten)

    def _check(self, lo: int, hi: int) -> None:
        if not (0 <= lo <= hi < (1 << self.width)):
            raise ValueError(f"interval [{lo}, {hi}] out of range for width {self.width}")

    def forget(self, lo: int, hi: Optional[int] = None) -> None:
        """遗忘单个编号或闭区间 [lo, hi]；多次请求允许交叠。"""
        lo = int(lo)
        hi = lo if hi is None else int(hi)
        self._check(lo, hi)
        self._forgotten = _insert_interval(self._forgotten, lo, hi)

    def free_intervals(self) -> List[Interval]:
        return _complement(self._forgotten, self.width)

    def export(self) -> Export:
        """导出恰好覆盖全部未遗忘叶的前缀种子集合。

        覆盖分解只落在未遗忘区间内部，因此导出物中任一节点
        都不会覆盖已遗忘的叶。
        """
        nodes: List[Node] = []
        for lo, hi in self.free_intervals():
            for depth, prefix in cover_interval(lo, hi, self.width):
                nodes.append(
                    Node(depth, prefix, derive_seed(self.root_seed, prefix, depth))
                )
        return Export(self.width, nodes)

    def record_key(self, rid: int) -> bytes:
        """归档方直接由根种子派生的记录读取密钥（用于一致性核对）。"""
        if not (0 <= rid < (1 << self.width)):
            raise ValueError("record id out of range")
        return record_key_from_leaf(derive_seed(self.root_seed, rid, self.width))


# ---------------------------------------------------------------------------
# 合并两个同源保管点的导出物
# ---------------------------------------------------------------------------

def _derive_from_export(exp: Export, depth: int, prefix: int) -> Optional[bytes]:
    """在导出物中寻找 (depth, prefix) 的祖先（或自身）节点并向下派生。"""
    for n in exp.nodes:
        if n.depth <= depth and (prefix >> (depth - n.depth)) == n.prefix:
            rest = depth - n.depth
            suffix = prefix & ((1 << rest) - 1) if rest else 0
            return derive_seed(n.seed, suffix, rest)
    return None


def merge_exports(a: Export, b: Export) -> Export:
    """合并两个来源相同的导出物，只保留两边都可读的编号。

    合并结果覆盖的叶 = a 覆盖的叶 ∩ b 覆盖的叶。
    覆盖节点一律取自两边均未遗忘区域的规范分解，因此任何已被
    任一方丢弃的祖先（其范围覆盖某方已遗忘的叶）都不会被恢复。
    """
    if a.width != b.width:
        raise ValueError("width mismatch")
    width = a.width
    forgotten = _union(
        _complement(a.covered_intervals(), width),
        _complement(b.covered_intervals(), width),
    )
    nodes: List[Node] = []
    for lo, hi in _complement(forgotten, width):
        for depth, prefix in cover_interval(lo, hi, width):
            seed = _derive_from_export(a, depth, prefix)
            if seed is None:
                seed = _derive_from_export(b, depth, prefix)
            if seed is None:  # 该区域在两边都可读时必然存在祖先种子
                raise ValueError("exports are not mergeable: missing ancestor seed")
            nodes.append(Node(depth, prefix, seed))
    return Export(width, nodes)
