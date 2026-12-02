"""外包档案库（出证方）。

档案库保存每个版本的不可变 Merkle 树，按审计员请求做剪枝式范围遍历：

* 子树承诺范围与本页切片**不相交** → 整棵折叠（只发节点头，不发行）；
* 碰到切片边界的子树 → 递归展开到叶子，用范围外叶子证明“没有遗漏”；
* 区间内叶子 → 作为命中行返回，证明中带完整行；
* 区间外叶子 → 证明中只带键与行摘要，绝不带正文。
"""

from __future__ import annotations

from dataclasses import dataclass

from .keys import CompositeKey, KeyRange
from .proof import (
    FoldedNode,
    InRangeLeaf,
    InternalProof,
    OutOfRangeLeaf,
    ProofNode,
    payload_blob,
    row_to_wire,
)
from .token import ContinuationToken
from .tree import (
    EMPTY_ROOT,
    LeafNode,
    Node,
    RootSeal,
    Row,
    build_tree,
    root_digest,
)
from .wire import Page, Slice


@dataclass(frozen=True)
class _Version:
    seal: RootSeal
    root: Node | None  # None 表示空树


class ArchiveLibrary:
    """持有多版树并对外出证的档案库。"""

    def __init__(self, mac_key: bytes) -> None:
        if not isinstance(mac_key, (bytes, bytearray)) or len(mac_key) < 16:
            raise ValueError("MAC 密钥至少 16 字节")
        self._mac_key = bytes(mac_key)
        self._versions: dict[int, _Version] = {}

    @property
    def mac_key(self) -> bytes:
        return self._mac_key

    def publish(self, version: int, rows: list[Row], issued_at: str) -> RootSeal:
        """构建并发布一个新版本（封存根应同步留给本单位登记册）。"""
        if version in self._versions:
            raise ValueError(f"版本 {version} 已存在")
        tree = build_tree(rows)
        seal = RootSeal(version, root_digest(tree), issued_at)
        self._versions[version] = _Version(seal, tree)
        return seal

    def root_of(self, version: int) -> bytes:
        return self._require_version(version).seal.root

    def _require_version(self, version: int) -> _Version:
        try:
            return self._versions[version]
        except KeyError:
            from .errors import UnknownVersionError

            raise UnknownVersionError(f"档案库没有版本 {version}") from None

    # ------------------------------------------------------------------ #
    # 出证
    # ------------------------------------------------------------------ #

    def first_page(
        self,
        version: int,
        query: KeyRange,
        page_size: int,
    ) -> Page:
        if page_size < 1:
            raise ValueError("page_size 至少为 1")
        slice_ = Slice(
            lower=query.lower,
            upper=query.upper,
            lower_inclusive=query.lower_inclusive,
            upper_inclusive=query.upper_inclusive,
        )
        return self._serve(version, query, slice_, page_size, page_index=0)

    def next_page(
        self,
        version: int,
        query: KeyRange,
        page_size: int,
        token: ContinuationToken,
    ) -> Page:
        """按续读凭据出下一页。

        版本可与凭据中的 ``prev_version`` 不同（库在翻页间发布了新根）；
        凭据只负责绑定“上一页末键/根/范围”，本页按请求版本独立出证。
        """
        if page_size < 1:
            raise ValueError("page_size 至少为 1")
        # 新切片下界是上一页末键的紧随位置（严格大于）。
        slice_ = Slice(
            lower=token.last_key,
            lower_inclusive=False,
            upper=query.upper,
            upper_inclusive=query.upper_inclusive,
        )
        return self._serve(
            version, query, slice_, page_size, page_index=token.page_index + 1
        )

    def _serve(
        self,
        version: int,
        query: KeyRange,
        slice_: Slice,
        page_size: int,
        page_index: int,
    ) -> Page:
        published = self._require_version(version)
        tree = published.root

        if tree is None:
            # 空树：没有证明节点，根就是固定空根；必然是末页。
            return Page(
                version=version,
                root=EMPTY_ROOT,
                query=query,
                slice_=slice_,
                rows=(),
                proof=None,
                empty_tree=True,
                page_index=page_index,
                tree_min=None,
                tree_max=None,
                continuation=None,
            )

        rows: list = []
        proof = self._traverse(tree, slice_, rows)

        # 证明覆盖整个切片，rows 收集到切片内全部命中行；页面只返回
        # 前 page_size 条，是否还有下一页由“命中总数 > 页大小”决定。
        all_hits = tuple(rows)
        page_rows = all_hits[:page_size]

        if len(all_hits) > page_size:
            # 本页被页大小截断：下一页从最后一条已返回行的紧随位置开始。
            last_key = page_rows[-1].key
            token = ContinuationToken(
                prev_version=version,
                prev_root=published.seal.root,
                query=query,
                last_key=last_key,
                page_index=page_index,
            )
        else:
            token = None
        return Page(
            version=version,
            root=published.seal.root,
            query=query,
            slice_=slice_,
            rows=page_rows,
            proof=proof,
            empty_tree=False,
            page_index=page_index,
            tree_min=tree.min_key,
            tree_max=tree.max_key,
            continuation=token,
        )

    def _traverse(
        self,
        node: Node,
        slice_: Slice,
        rows: list,
    ) -> ProofNode:
        if isinstance(node, LeafNode):
            if slice_.contains(node.key):
                # 命中行：证明携带完整正文，同时作为命中行收集。
                wire = row_to_wire(_leaf_row(node))
                rows.append(wire)
                return InRangeLeaf(
                    key=node.key,
                    payload_blob=payload_blob(node.payload),
                    leaf_digest=node.leaf_digest,
                )
            # 范围外叶子：只发键与摘要，正文永不进入证明。
            return OutOfRangeLeaf(node.key, node.leaf_digest)

        # 内部节点：承诺范围与切片不相交即整棵折叠。
        if not _slice_overlaps(slice_, node.min_key, node.max_key):
            return FoldedNode(
                min_key=node.min_key,
                max_key=node.max_key,
                leaf_count=node.leaf_count,
                child_digests=node.child_digests,
            )

        left = self._traverse(node.left, slice_, rows)
        right = self._traverse(node.right, slice_, rows)
        return InternalProof(
            min_key=node.min_key,
            max_key=node.max_key,
            leaf_count=node.leaf_count,
            left=left,
            right=right,
            child_digests=node.child_digests,
        )


def _leaf_row(leaf: LeafNode) -> Row:
    return Row(
        business_key=leaf.key.business_key,
        row_number=leaf.key.row_number,
        payload=leaf.payload,
    )


def _slice_overlaps(slice_: Slice, lo: CompositeKey, hi: CompositeKey) -> bool:
    """闭子树范围 ``[lo, hi]`` 是否与切片相交。"""
    if slice_.lower is not None:
        if slice_.lower_inclusive:
            if hi < slice_.lower:
                return False
        elif hi <= slice_.lower:
            return False
    if slice_.upper is not None:
        if slice_.upper_inclusive:
            if slice_.upper < lo:
                return False
        elif slice_.upper <= lo:
            return False
    return True
