"""有序 Merkle 树与本单位封存根登记册。

树由整版行数据构建一次、不可变；每个节点承诺：

* 自身覆盖范围（最小/最大复合键，均为闭区间端点）；
* 叶数（用于复核整树是否被完整遍历）；
* 有序子摘要（左到右，顺序由编码固定）。

叶子摘要覆盖复合键与正文；内部节点只覆盖子摘要，因此折叠子树时
不会泄露任何行正文字段。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .encoding import (
    TAG_EMPTY,
    TAG_LEAF,
    TAG_NODE,
    digest,
    frame,
    tagged,
    u64,
)
from .errors import UnknownVersionError
from .keys import CompositeKey


@dataclass(frozen=True)
class Row:
    """一行业务数据：复合键 + 正文字段。"""

    business_key: str
    row_number: int
    payload: dict

    @property
    def key(self) -> CompositeKey:
        return CompositeKey(self.business_key, self.row_number)


@dataclass(frozen=True)
class LeafNode:
    key: CompositeKey
    payload: dict
    leaf_digest: bytes  # 行承诺（含正文）
    node_digest: bytes  # 作为树节点的承诺（含叶子标签与键）

    @property
    def min_key(self) -> CompositeKey:
        return self.key

    @property
    def max_key(self) -> CompositeKey:
        return self.key

    @property
    def leaf_count(self) -> int:
        return 1


@dataclass(frozen=True)
class InternalNode:
    left: "Node"
    right: "Node"
    min_key: CompositeKey
    max_key: CompositeKey
    leaf_count: int
    node_digest: bytes
    # 有序子摘要直接固化在节点上，折叠证明只暴露这两个不透明摘要。
    child_digests: tuple[bytes, bytes] = field(compare=False)


Node = LeafNode | InternalNode

# 空树的固定根：带独立域标签的空前映像。
EMPTY_ROOT = digest(tagged(tag=TAG_EMPTY))


def leaf_commit_digest(row: Row) -> bytes:
    """行（叶子正文）承诺：``TAG_LEAF || 键 || 规范化正文``。"""
    from .encoding import canonical_payload

    preimage = tagged(
        row.key.encode(),
        canonical_payload(row.payload),
        tag=TAG_LEAF,
    )
    return digest(preimage)


def build_tree(rows: list[Row]) -> Node | None:
    """按复合键排序后构建不可变有序 Merkle 树。

    重复复合键会被拒绝；空列表返回 ``None``（根为 :data:`EMPTY_ROOT`）。
    """
    ordered = sorted(rows, key=lambda r: r.key)
    keys = [r.key for r in ordered]
    for prev, nxt in zip(keys, keys[1:]):
        if prev == nxt:
            raise ValueError(f"重复复合键: {prev}")
    if not ordered:
        return None
    layer: list[Node] = [
        LeafNode(
            key=r.key,
            payload=r.payload,
            leaf_digest=leaf_commit_digest(r),
            node_digest=b"",  # 下方填充
        )
        for r in ordered
    ]
    # 叶子节点承诺与行承诺使用不同前映像：叶子节点摘要带键与行摘要。
    layer = [
        LeafNode(
            key=leaf.key,
            payload=leaf.payload,
            leaf_digest=leaf.leaf_digest,
            node_digest=digest(
                tagged(
                    leaf.key.encode(),
                    leaf.leaf_digest,
                    tag=TAG_LEAF,
                )
            ),
        )
        for leaf in layer
    ]
    while len(layer) > 1:
        nxt: list[Node] = []
        for i in range(0, len(layer), 2):
            left = layer[i]
            if i + 1 < len(layer):
                right = layer[i + 1]
                nxt.append(_make_internal(left, right))
            else:
                # 奇数节点直接提升，保持全序与平衡结构简单可复现。
                nxt.append(left)
        layer = nxt
    return layer[0]


def _make_internal(left: Node, right: Node) -> InternalNode:
    if right.max_key < left.min_key:  # 防御性检查，正常构建不会触发。
        raise ValueError("子节点顺序颠倒")
    child_digests = (left.node_digest, right.node_digest)
    # 范围端点、叶数、有序子摘要各自成帧，字段边界明确。
    preimage = tagged(
        left.min_key.encode(),
        right.max_key.encode(),
        u64(left.leaf_count + right.leaf_count),
        frame(child_digests[0]) + frame(child_digests[1]),
        tag=TAG_NODE,
    )
    return InternalNode(
        left=left,
        right=right,
        min_key=left.min_key,
        max_key=right.max_key,
        leaf_count=left.leaf_count + right.leaf_count,
        node_digest=digest(preimage),
        child_digests=child_digests,
    )


def root_digest(root: Node | None) -> bytes:
    """树（含空树）的封存根摘要。"""
    return EMPTY_ROOT if root is None else root.node_digest


@dataclass(frozen=True)
class RootSeal:
    """一条封存根记录：版本号、根摘要与时间戳。"""

    version: int
    root: bytes
    issued_at: str

    def __post_init__(self) -> None:
        if not isinstance(self.version, int) or isinstance(self.version, bool):
            raise TypeError("version 必须是整数")
        if self.version < 1:
            raise ValueError("版本号从 1 开始")
        if not isinstance(self.root, (bytes, bytearray)) or len(self.root) != 32:
            raise ValueError("根摘要必须是 32 字节")
        if not isinstance(self.issued_at, str) or not self.issued_at:
            raise ValueError("issued_at 必须是非空字符串（建议 ISO-8601）")

    def encode(self) -> bytes:
        from .encoding import TAG_SEAL

        return tagged(
            u64(self.version),
            bytes(self.root),
            self.issued_at.encode("utf-8"),
            tag=TAG_SEAL,
        )


class RootRegistry:
    """本单位持有的封存根登记册（审计员唯一信任根）。"""

    def __init__(self) -> None:
        self._seals: dict[int, RootSeal] = {}

    def seal(self, version: int, root: bytes, issued_at: str) -> RootSeal:
        """封存一版根；版本号不可复用。"""
        if version in self._seals:
            raise ValueError(f"版本 {version} 已封存，不可覆盖")
        record = RootSeal(version, bytes(root), issued_at)
        self._seals[version] = record
        return record

    def get(self, version: int) -> RootSeal:
        try:
            return self._seals[version]
        except KeyError:
            raise UnknownVersionError(f"版本 {version} 未在本单位封存") from None

    def contains(self, version: int, root: bytes) -> bool:
        record = self._seals.get(version)
        return record is not None and record.root == bytes(root)

    def versions(self) -> tuple[int, ...]:
        return tuple(sorted(self._seals))

    def latest(self) -> RootSeal:
        if not self._seals:
            raise UnknownVersionError("登记册为空")
        return self._seals[max(self._seals)]
