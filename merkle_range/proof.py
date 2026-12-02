"""范围证明节点与可传输线格式。

证明是一棵剪枝后的节点树，共四种节点：

* :class:`InRangeLeaf`  —— 区间内叶子，携带完整行（键 + 正文规范字节 + 行摘要）；
* :class:`OutOfRangeLeaf` —— 区间外边界叶子，**只带键与行摘要，不含正文**；
* :class:`FoldedNode` —— 整棵与查询区间不相交的子树，折叠为节点头
  （范围、叶数、有序子摘要），不含任何子孙行；
* :class:`InternalProof` —— 碰到边界被展开的内部节点，携带左右证明子树。

复核方用节点头重算每个摘要并与封存根串联，因此折叠节点的范围/叶数/
子摘要全部经过哈希认证，出证方无法靠“谎称子树在范围外”藏行。
"""

from __future__ import annotations

from dataclasses import dataclass

from .encoding import (
    PROOF_TAG_FOLDED,
    PROOF_TAG_LEAF_IN,
    PROOF_TAG_LEAF_OUT,
    PROOF_TAG_NODE,
    ByteReader,
    canonical_payload,
    digest,
    frame,
    tagged,
    u64,
)
from .keys import CompositeKey
from .tree import TAG_LEAF, TAG_NODE, Row


@dataclass(frozen=True)
class InRangeLeaf:
    key: CompositeKey
    payload_blob: bytes  # 正文的规范化字节（出证/复核双方用同一编码）
    leaf_digest: bytes  # 行承诺，复核方据键+正文重算并比对

    def __post_init__(self) -> None:
        if len(self.leaf_digest) != 32:
            raise ValueError("行摘要必须是 32 字节")
        if not isinstance(self.payload_blob, (bytes, bytearray)):
            raise TypeError("正文负载必须是规范编码后的字节")


@dataclass(frozen=True)
class OutOfRangeLeaf:
    key: CompositeKey
    leaf_digest: bytes  # 只有行摘要；正文刻意缺席

    def __post_init__(self) -> None:
        if len(self.leaf_digest) != 32:
            raise ValueError("行摘要必须是 32 字节")


@dataclass(frozen=True)
class FoldedNode:
    min_key: CompositeKey
    max_key: CompositeKey
    leaf_count: int
    child_digests: tuple[bytes, bytes]

    def __post_init__(self) -> None:
        if len(self.child_digests) != 2 or any(
            len(d) != 32 for d in self.child_digests
        ):
            raise ValueError("折叠节点必须携带两个 32 字节有序子摘要")
        if self.leaf_count < 1:
            raise ValueError("折叠节点叶数至少为 1")


@dataclass(frozen=True)
class InternalProof:
    min_key: CompositeKey
    max_key: CompositeKey
    leaf_count: int
    left: "ProofNode"
    right: "ProofNode"
    child_digests: tuple[bytes, bytes]


ProofNode = InRangeLeaf | OutOfRangeLeaf | InternalProof | FoldedNode


def payload_blob(payload: dict) -> bytes:
    """把字典正文转成规范字节。"""
    return canonical_payload(payload)


def row_leaf_digest(key: CompositeKey, payload_blob: bytes) -> bytes:
    """重算行承诺（正文摘要）。"""
    return digest(tagged(key.encode(), payload_blob, tag=TAG_LEAF))


def leaf_node_digest(key: CompositeKey, leaf_digest: bytes) -> bytes:
    """重算叶子节点摘要（节点前映像，不含正文，只含行摘要）。"""
    return digest(tagged(key.encode(), leaf_digest, tag=TAG_LEAF))


def internal_node_digest(node: FoldedNode | InternalProof) -> bytes:
    """重算内部节点摘要：范围 + 叶数 + 有序子摘要。"""
    return digest(
        tagged(
            node.min_key.encode(),
            node.max_key.encode(),
            u64(node.leaf_count),
            frame(node.child_digests[0]) + frame(node.child_digests[1]),
            tag=TAG_NODE,
        )
    )


def proof_node_digest(node: ProofNode) -> bytes:
    """任意证明节点对外承诺的节点摘要。"""
    if isinstance(node, (InRangeLeaf, OutOfRangeLeaf)):
        return leaf_node_digest(node.key, node.leaf_digest)
    return internal_node_digest(node)


# --------------------------------------------------------------------------- #
# 线格式：标签字节 + 字段帧；递归编码，严格解析。
# --------------------------------------------------------------------------- #

def _encode_key(key: CompositeKey) -> bytes:
    # CompositeKey.encode 自带长度帧，直接拼接。
    return key.encode()


def encode_proof(node: ProofNode) -> bytes:
    if isinstance(node, InRangeLeaf):
        return (
            bytes([PROOF_TAG_LEAF_IN])
            + _encode_key(node.key)
            + frame(node.payload_blob)
            + frame(node.leaf_digest)
        )
    if isinstance(node, OutOfRangeLeaf):
        return (
            bytes([PROOF_TAG_LEAF_OUT])
            + _encode_key(node.key)
            + frame(node.leaf_digest)
        )
    if isinstance(node, FoldedNode):
        return (
            bytes([PROOF_TAG_FOLDED])
            + _encode_key(node.min_key)
            + _encode_key(node.max_key)
            + u64(node.leaf_count)
            + frame(node.child_digests[0])
            + frame(node.child_digests[1])
        )
    # InternalProof
    return (
        bytes([PROOF_TAG_NODE])
        + _encode_key(node.min_key)
        + _encode_key(node.max_key)
        + u64(node.leaf_count)
        + frame(node.child_digests[0])
        + frame(node.child_digests[1])
        + encode_proof(node.left)
        + encode_proof(node.right)
    )


def decode_proof(reader: ByteReader) -> ProofNode:
    tag = reader.read_u8()
    if tag == PROOF_TAG_LEAF_IN:
        key = CompositeKey.decode(reader)
        blob = reader.read_frame()
        leaf_digest = reader.read_frame()
        return InRangeLeaf(key, blob, leaf_digest)
    if tag == PROOF_TAG_LEAF_OUT:
        key = CompositeKey.decode(reader)
        leaf_digest = reader.read_frame()
        return OutOfRangeLeaf(key, leaf_digest)
    if tag == PROOF_TAG_FOLDED:
        min_key = CompositeKey.decode(reader)
        max_key = CompositeKey.decode(reader)
        leaf_count = reader.read_u64()
        d0 = reader.read_frame()
        d1 = reader.read_frame()
        return FoldedNode(min_key, max_key, leaf_count, (d0, d1))
    if tag == PROOF_TAG_NODE:
        min_key = CompositeKey.decode(reader)
        max_key = CompositeKey.decode(reader)
        leaf_count = reader.read_u64()
        d0 = reader.read_frame()
        d1 = reader.read_frame()
        left = decode_proof(reader)
        right = decode_proof(reader)
        return InternalProof(
            min_key, max_key, leaf_count, left, right, (d0, d1)
        )
    raise ValueError(f"未知证明节点标签: 0x{tag:02x}")


# --------------------------------------------------------------------------- #
# 页面中的行（与证明中的 InRangeLeaf 分开承载，复核时逐一比对）。
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class WireRow:
    key: CompositeKey
    payload_blob: bytes
    leaf_digest: bytes


def row_to_wire(row: Row) -> WireRow:
    blob = payload_blob(row.payload)
    return WireRow(row.key, blob, row_leaf_digest(row.key, blob))


def wire_row_digest(row: WireRow) -> bytes:
    return row_leaf_digest(row.key, row.payload_blob)
