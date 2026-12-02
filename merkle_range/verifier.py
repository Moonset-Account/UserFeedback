"""审计员复核模块。

复核只依赖本单位封存根登记册，不信任档案库返回的任何明文。单页复核
:meth:`Verifier.verify_page` 与整段拼接 :meth:`Verifier.stitch` 都基于
同一组密码学检查：

1. **根认证**：重算证明树根摘要，必须等于封存根；证明根必须已封存。
2. **结构完整**：证明中所有内部节点的有序子摘要、范围、叶数全部重算；
   折叠节点头也参与哈希，无法被谎报。
3. **叶数闭合**：证明各叶子与折叠子树的叶数之和等于根承诺叶数，
   说明整棵树都被遍历，没有子树被静默丢弃。
4. **折叠不相交**：折叠子树承诺范围与本页切片不相交，不可能藏命中行。
5. **边界覆盖**：切片下界之下、上界之上都由折叠子树或范围外叶子覆盖，
   证明“上一页末键与本页首行之间没有遗漏”“末页之后没有遗漏”。
6. **隐私**：范围外叶子节点不含正文字段（线格式层面不存在该字段）。
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import VerificationError
from .keys import CompositeKey
from .proof import (
    FoldedNode,
    InRangeLeaf,
    InternalProof,
    OutOfRangeLeaf,
    ProofNode,
    leaf_node_digest,
    internal_node_digest,
    row_leaf_digest,
    wire_row_digest,
)
from .tree import EMPTY_ROOT
from .wire import Page, Slice


@dataclass(frozen=True)
class VerifiedPage:
    """单页复核结果。"""

    version: int
    rows: tuple  # tuple[WireRow]
    is_terminal: bool  # True = 末页（无续读凭据）
    empty_tree: bool
    below_covered: bool  # 下界之外的内容已被折叠/范围外叶子覆盖
    above_covered: bool  # 上界之外的内容已被覆盖


class Verifier:
    def __init__(self, registry, mac_key: bytes) -> None:
        self._registry = registry
        self._mac_key = bytes(mac_key)

    # ------------------------------------------------------------------ #
    # 单页复核
    # ------------------------------------------------------------------ #

    def verify_page(self, page: Page) -> VerifiedPage:
        # 1. 根必须已在本单位封存。
        if not self._registry.contains(page.version, page.root):
            raise VerificationError(
                f"版本 {page.version} 的根未封存或与登记册不一致"
            )

        if page.empty_tree:
            if page.root != EMPTY_ROOT:
                raise VerificationError("空树标记与非空空根矛盾")
            if page.rows:
                raise VerificationError("空树页面不应携带行")
            if page.proof is not None:
                raise VerificationError("空树页面不应携带证明节点")
            if page.continuation is not None:
                raise VerificationError("空树页面不应签发续读凭据")
            return VerifiedPage(
                version=page.version,
                rows=(),
                is_terminal=True,
                empty_tree=True,
                below_covered=True,
                above_covered=True,
            )

        if page.proof is None:
            raise VerificationError("非空树页面缺少证明树")

        stats = _ProofStats()
        self._walk_and_check(page.proof, page.slice_, stats, depth=0)

        # 2. 证明根摘要必须等于封存根。
        recomputed_root = _node_digest(page.proof)
        if recomputed_root != page.root:
            raise VerificationError("证明根摘要与封存根不一致")

        # 2b. 页面声称的整树端点必须与证明根承诺范围一致；端点因此
        # 被封存根认证，可用于判断“下界之外根本没有行”。
        if page.tree_min != _subtree_min(page.proof):
            raise VerificationError("页面整树最小键与证明根不一致")
        if page.tree_max != _subtree_max(page.proof):
            raise VerificationError("页面整树最大键与证明根不一致")

        # 3. 叶数闭合：证明覆盖的叶数必须等于根承诺叶数。
        if stats.leaf_count != _root_leaf_count(page.proof):
            raise VerificationError("证明叶数与根承诺叶数不一致")

        # 4. 边界覆盖检查。
        self._check_boundaries(page, stats)

        # 5. 页面行与证明中区间内叶子严格一致。
        self._check_rows(page, stats)

        # 6. 续读凭据与页面状态自洽。
        is_terminal = page.continuation is None
        if not is_terminal:
            self._check_continuation(page)

        return VerifiedPage(
            version=page.version,
            rows=page.rows,
            is_terminal=is_terminal,
            empty_tree=False,
            below_covered=stats.below_covered,
            above_covered=stats.above_covered,
        )

    def _walk_and_check(
        self,
        node: ProofNode,
        slice_: Slice,
        stats: "_ProofStats",
        depth: int,
    ) -> None:
        if isinstance(node, InRangeLeaf):
            # 区间内叶子必须落在切片中。
            if not slice_.contains(node.key):
                raise VerificationError(
                    f"区间内叶子 {node.key.business_key}#"
                    f"{node.key.row_number} 实际落在切片外"
                )
            # 行承诺必须与正文自洽。
            if row_leaf_digest(node.key, node.payload_blob) != node.leaf_digest:
                raise VerificationError("区间内行正文与其行承诺不一致")
            stats.in_range_keys.append(node.key)
            stats.leaf_count += 1
            return

        if isinstance(node, OutOfRangeLeaf):
            # 范围外叶子必须确实在切片外（隐私节点只允许出现在边界）。
            if slice_.contains(node.key):
                raise VerificationError("标记为范围外的叶子实际落在切片内")
            stats.leaf_count += 1
            self._mark_boundary(node.key, slice_, stats)
            return

        if isinstance(node, FoldedNode):
            # 折叠子树必须与切片不相交，否则可能藏有命中行。
            if _slice_overlaps(slice_, node.min_key, node.max_key):
                raise VerificationError(
                    "折叠子树承诺范围与本页切片相交，存在遗漏命中行的风险"
                )
            if node.max_key < node.min_key:
                raise VerificationError("折叠节点范围颠倒")
            stats.leaf_count += node.leaf_count
            self._mark_folded_boundary(node, slice_, stats)
            return

        if isinstance(node, InternalProof):
            # 内部节点头自洽：范围与叶数必须等于左右子节点汇总。
            if node.min_key != _subtree_min(node.left):
                raise VerificationError("内部节点最小键与左子树不一致")
            if node.max_key != _subtree_max(node.right):
                raise VerificationError("内部节点最大键与右子树不一致")
            if node.leaf_count != _subtree_count(node.left) + _subtree_count(
                node.right
            ):
                raise VerificationError("内部节点叶数与子树不一致")
            # 有序子摘要必须与重算的子节点摘要一致；节点头本身的摘要
            # （internal_node_digest）在根比对中被封存根串联认证。
            left_digest = _node_digest(node.left)
            right_digest = _node_digest(node.right)
            if (left_digest, right_digest) != tuple(node.child_digests):
                raise VerificationError("内部节点有序子摘要与子证明不一致")
            self._walk_and_check(node.left, slice_, stats, depth + 1)
            self._walk_and_check(node.right, slice_, stats, depth + 1)
            return

        raise VerificationError(f"未知证明节点类型: {type(node)!r}")

    def _mark_boundary(
        self, key: CompositeKey, slice_: Slice, stats: "_ProofStats"
    ) -> None:
        if _key_below_slice(key, slice_):
            stats.below_covered = True
        if _key_above_slice(key, slice_):
            stats.above_covered = True

    def _mark_folded_boundary(
        self, node: FoldedNode, slice_: Slice, stats: "_ProofStats"
    ) -> None:
        if slice_.lower is not None and _key_below_slice(node.max_key, slice_):
            stats.below_covered = True
        if slice_.upper is not None and _key_above_slice(node.min_key, slice_):
            stats.above_covered = True

    def _check_boundaries(self, page: Page, stats: "_ProofStats") -> None:
        slice_ = page.slice_
        # 有下界时，下界之外必须满足二者之一：
        #   a) 证明里有覆盖物（折叠子树/范围外叶子）；
        #   b) 整树最小键已不低于下界 —— 下界之外在树中根本不存在行。
        if slice_.lower is not None and not stats.below_covered:
            if not _key_below_slice(page.tree_min, slice_):
                stats.below_covered = True
            else:
                raise VerificationError(
                    "切片下界之外缺少覆盖证明，无法排除遗漏行"
                )
        # 末页（无续读凭据）必须覆盖上界之外，证明查询上界外没有遗漏；
        # 同理允许“整树最大键已不高于上界”。
        if page.continuation is None and slice_.upper is not None:
            if not stats.above_covered:
                if not _key_above_slice(page.tree_max, slice_):
                    stats.above_covered = True
                else:
                    raise VerificationError(
                        "末页上界之外缺少覆盖证明，无法排除遗漏行"
                    )
        # 无界查询的开放侧天然没有“之外”。
        if slice_.lower is None:
            stats.below_covered = True
        if slice_.upper is None:
            stats.above_covered = True

    def _check_rows(self, page: Page, stats: "_ProofStats") -> None:
        # 证明中的区间内叶子是该切片下的全部命中（由叶数闭合与折叠不相交
        # 共同保证）；页面行必须是其中的一个**严格前缀**。
        in_range = stats.in_range_keys
        if len(page.rows) > len(in_range):
            raise VerificationError("页面行数超过证明中区间内叶子数")
        if not page.rows and in_range:
            raise VerificationError("切片存在命中行却返回空页")
        previous: CompositeKey | None = None
        for row, key in zip(page.rows, in_range):
            if row.key != key:
                raise VerificationError(
                    "页面行不是证明区间内叶子的严格前缀"
                )
            if wire_row_digest(row) != _leaf_commit_for(page, key):
                raise VerificationError("页面行承诺与证明叶子承诺不一致")
            if previous is not None and not previous < row.key:
                raise VerificationError("页面行未按复合键严格递增")
            previous = row.key
        # 所有行必须落在切片内。
        for row in page.rows:
            if not page.slice_.contains(row.key):
                raise VerificationError("页面存在切片外的命中行")
        # 续读状态与前缀关系自洽：
        #   有未返回命中 => 必须签发凭据；全部返回 => 不得签发凭据。
        has_more = len(in_range) > len(page.rows)
        if has_more and page.continuation is None:
            raise VerificationError("切片仍有未返回命中却缺少续读凭据")
        if not has_more and page.continuation is not None:
            raise VerificationError("切片已全部返回却违规签发续读凭据")
        stats.total_hits = len(in_range)
        stats.returned = len(page.rows)

    def _check_continuation(self, page: Page) -> None:
        token = page.continuation
        # 凭据 MAC 由解析时校验；这里核对绑定关系。
        if token.prev_version != page.version:
            raise VerificationError("续读凭据绑定的版本与本页不一致")
        if token.prev_root != page.root:
            raise VerificationError("续读凭据绑定的根与本页根不一致")
        if token.query != page.query:
            raise VerificationError("续读凭据绑定的查询范围与本页不一致")
        if not page.rows:
            raise VerificationError("空结果页不允许签发续读凭据")
        if token.last_key != page.rows[-1].key:
            raise VerificationError(
                "续读凭据未绑定本页最后一个复合键"
            )
        # 末键必须落在本页切片内。
        if not page.slice_.contains(token.last_key):
            raise VerificationError("续读凭据末键落在本页切片之外")

    # ------------------------------------------------------------------ #
    # 整段拼接
    # ------------------------------------------------------------------ #

    def stitch(self, pages: list[Page]) -> list:
        """逐页复核并检查相邻页的续读链，返回全部命中行。

        每一页用各自版本的封存根独立验证；若翻页间库发布了新根，
        相邻页版本不同是允许的，但续读凭据的根/末键绑定必须逐页闭合。
        """
        if not pages:
            raise VerificationError("拼接至少需要一页")

        all_rows: list = []
        previous: Page | None = None
        for index, page in enumerate(pages):
            verified = self.verify_page(page)

            if previous is not None:
                self._check_link(previous, page)

            all_rows.extend(page.rows)
            if verified.is_terminal and index != len(pages) - 1:
                raise VerificationError("末页之后仍出现后续页面")
            previous = page

        # 末页必须是终页。
        if pages[-1].continuation is not None:
            raise VerificationError("拼接序列的最后一页不是终页")

        # 全局键序严格递增（跨页也不能重复或乱序）。
        last_key: CompositeKey | None = None
        for row in all_rows:
            if last_key is not None and not last_key < row.key:
                raise VerificationError(
                    "拼接结果存在重复或乱序复合键，续读链出现重叠/缺口"
                )
            last_key = row.key
        return all_rows

    def _check_link(self, previous: Page, current: Page) -> None:
        if previous.continuation is None:
            raise VerificationError("上一页没有续读凭据，无法衔接")
        token = previous.continuation
        # 查询范围必须逐页一致。
        if token.query != current.query:
            raise VerificationError("相邻页查询范围不一致")
        # 本页切片必须从凭据末键的紧随位置开始。
        if current.slice_.lower != token.last_key:
            raise VerificationError(
                "本页切片下界不是上一页续读凭据绑定的末键"
            )
        if current.slice_.lower_inclusive:
            raise VerificationError(
                "本页切片下界必须严格在上一页末键之后（开区间）"
            )
        # 上界与开闭性必须一致。
        if current.slice_.upper != previous.slice_.upper:
            raise VerificationError("相邻页切片上界不一致")
        if (
            current.slice_.upper_inclusive
            != previous.slice_.upper_inclusive
        ):
            raise VerificationError("相邻页切片上界开闭性不一致")
        # 页序号连续。
        if current.page_index != token.page_index + 1:
            raise VerificationError("页序号不连续")
        # 本页若有行，首行必须严格紧随末键（键序检查 + 下界覆盖证明
        # 已在 verify_page 中保证二者之间无行）。
        if current.rows and not token.last_key < current.rows[0].key:
            raise VerificationError("本页首行没有严格紧随上一页末键")


# --------------------------------------------------------------------------- #
# 辅助结构与纯函数
# --------------------------------------------------------------------------- #

class _ProofStats:
    def __init__(self) -> None:
        self.in_range_keys: list[CompositeKey] = []
        self.leaf_count = 0
        self.below_covered = False
        self.above_covered = False
        self.total_hits = 0
        self.returned = 0


def _node_digest(node: ProofNode) -> bytes:
    if isinstance(node, (InRangeLeaf, OutOfRangeLeaf)):
        return leaf_node_digest(node.key, node.leaf_digest)
    return internal_node_digest(node)


def _subtree_min(node: ProofNode) -> CompositeKey:
    if isinstance(node, (InRangeLeaf, OutOfRangeLeaf)):
        return node.key
    return node.min_key


def _subtree_max(node: ProofNode) -> CompositeKey:
    if isinstance(node, (InRangeLeaf, OutOfRangeLeaf)):
        return node.key
    return node.max_key


def _subtree_count(node: ProofNode) -> int:
    if isinstance(node, (InRangeLeaf, OutOfRangeLeaf)):
        return 1
    return node.leaf_count


def _root_leaf_count(node: ProofNode) -> int:
    return _subtree_count(node)


def _slice_overlaps(slice_: Slice, lo: CompositeKey, hi: CompositeKey) -> bool:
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


def _key_below_slice(key: CompositeKey, slice_: Slice) -> bool:
    """键是否严格位于切片下界之外（开区间时等于端点也算在外）。"""
    if slice_.lower is None:
        return False
    if slice_.lower_inclusive:
        return key < slice_.lower
    return key <= slice_.lower


def _key_above_slice(key: CompositeKey, slice_: Slice) -> bool:
    """键是否严格位于切片上界之外（开区间时等于端点也算在外）。"""
    if slice_.upper is None:
        return False
    if slice_.upper_inclusive:
        return slice_.upper < key
    return slice_.upper <= key


def _leaf_commit_for(page: Page, key: CompositeKey) -> bytes:
    for leaf in _iter_in_range(page.proof):
        if leaf.key == key:
            return leaf.leaf_digest
    raise VerificationError("证明中找不到对应区间内叶子")


def _iter_in_range(node: ProofNode):
    if isinstance(node, InRangeLeaf):
        yield node
    elif isinstance(node, InternalProof):
        yield from _iter_in_range(node.left)
        yield from _iter_in_range(node.right)
    # 折叠/范围外叶子不含区间内行。
