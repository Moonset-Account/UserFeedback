"""对抗性测试：恶意档案库的各类藏行/篡改尝试必须被复核拒绝。

所有“攻击”都在本地内存中构造，仅用于验证防御性判断，
不包含任何针对真实系统的利用代码。
"""

import unittest

from merkle_range import (
    KeyRange,
    Page,
    VerificationError,
)
from merkle_range.proof import (
    FoldedNode,
    InRangeLeaf,
    InternalProof,
    OutOfRangeLeaf,
    internal_node_digest,
    leaf_node_digest,
)
from tests.factories import build_setup, key, make_row


def _tamper(page, **changes):
    fields = dict(
        version=page.version,
        root=page.root,
        query=page.query,
        slice_=page.slice_,
        rows=page.rows,
        proof=page.proof,
        empty_tree=page.empty_tree,
        page_index=page.page_index,
        tree_min=page.tree_min,
        tree_max=page.tree_max,
        continuation=page.continuation,
    )
    fields.update(changes)
    return Page(**fields)


class HidingRowsAttackTests(unittest.TestCase):
    def setUp(self):
        rows = [make_row("k%02d" % i, i) for i in range(16)]
        self.library, self.registry, self.verifier = build_setup(rows)
        self.query = KeyRange(lower=key("k04", 4), upper=key("k11", 11))

    def test_folded_subtree_covering_hits_is_rejected(self):
        # 攻击：把一个实际包含命中行的子树谎称为范围外折叠。
        page = self.library.first_page(1, self.query, 100)
        attacker_fold = FoldedNode(
            min_key=key("k04", 4),
            max_key=key("k07", 7),  # 与切片相交
            leaf_count=4,
            child_digests=(b"\x0a" * 32, b"\x0b" * 32),
        )
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(_tamper(page, proof=attacker_fold, rows=()))

    def test_dropped_whole_subtree_breaks_leaf_count_closure(self):
        # 攻击：证明里直接少给一棵子树（用伪造的内部节点凑结构），
        # 叶数闭合与根哈希至少有一处失配。
        page = self.library.first_page(1, self.query, 100)
        root = page.proof
        # 取根的右子树作为“残缺证明”，其摘要不等于封存根。
        self.assertIsInstance(root, InternalProof)
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(
                _tamper(page, proof=root.right, rows=())
            )

    def test_internal_node_with_forged_child_digest_rejected(self):
        # 攻击：保留子证明，却把有序子摘要改成别的值。
        page = self.library.first_page(1, self.query, 100)

        def reforge(node):
            if isinstance(node, InternalProof):
                forged = InternalProof(
                    min_key=node.min_key,
                    max_key=node.max_key,
                    leaf_count=node.leaf_count,
                    left=reforge(node.left),
                    right=reforge(node.right),
                    child_digests=(b"\xcc" * 32, node.child_digests[1]),
                )
                return forged
            return node

        with self.assertRaises(VerificationError):
            self.verifier.verify_page(_tamper(page, proof=reforge(page.proof)))

    def test_in_range_leaf_relabeled_out_of_range_rejected(self):
        # 攻击：把命中叶子改标为范围外叶子（键仍在切片内）。
        page = self.library.first_page(1, self.query, 100)

        def relabel(node):
            if isinstance(node, InRangeLeaf) and node.key == key("k05", 5):
                return OutOfRangeLeaf(node.key, node.leaf_digest)
            if isinstance(node, InternalProof):
                return InternalProof(
                    min_key=node.min_key,
                    max_key=node.max_key,
                    leaf_count=node.leaf_count,
                    left=relabel(node.left),
                    right=relabel(node.right),
                    child_digests=node.child_digests,
                )
            return node

        # 重标后叶子节点摘要其实不变（键与行摘要未变），根哈希仍闭合，
        # 但“范围外叶子落在切片内”的语义检查必须拦截。
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(_tamper(page, proof=relabel(page.proof)))

    def test_folded_leaf_count_inflation_breaks_closure(self):
        # 攻击：折叠节点夸大叶数，使整树叶数对不上根承诺。
        page = self.library.first_page(1, self.query, 100)

        def inflate(node):
            if isinstance(node, FoldedNode):
                return FoldedNode(
                    min_key=node.min_key,
                    max_key=node.max_key,
                    leaf_count=node.leaf_count + 1,
                    child_digests=node.child_digests,
                )
            if isinstance(node, InternalProof):
                return InternalProof(
                    min_key=node.min_key,
                    max_key=node.max_key,
                    leaf_count=node.leaf_count,
                    left=inflate(node.left),
                    right=inflate(node.right),
                    child_digests=node.child_digests,
                )
            return node

        with self.assertRaises(VerificationError):
            self.verifier.verify_page(_tamper(page, proof=inflate(page.proof)))


class ContinuationChainAttackTests(unittest.TestCase):
    def setUp(self):
        rows = [make_row("k%02d" % i, i) for i in range(12)]
        self.library, self.registry, self.verifier = build_setup(rows)
        self.query = KeyRange(lower=key("k01", 1), upper=key("k10", 10))

    def test_page_whose_first_row_overlaps_previous_is_rejected(self):
        # 攻击：第二页切片下界错误地包含上一页末键（闭区间），制造重复行。
        from merkle_range.wire import Slice

        first = self.library.first_page(1, self.query, 3)
        second = self.library.next_page(
            1, self.query, 3, first.continuation
        )
        greedy_slice = Slice(
            lower=first.continuation.last_key,
            lower_inclusive=True,  # 应为 False
            upper=second.slice_.upper,
            upper_inclusive=second.slice_.upper_inclusive,
        )
        malicious = _tamper(second, slice_=greedy_slice)
        with self.assertRaises(VerificationError):
            self.verifier.stitch([first, malicious])

    def test_dropping_middle_page_breaks_index_chain(self):
        pages = [self.library.first_page(1, self.query, 2)]
        while pages[-1].continuation is not None:
            pages.append(
                self.library.next_page(
                    1, self.query, 2, pages[-1].continuation
                )
            )
        self.assertGreaterEqual(len(pages), 3)
        with self.assertRaises(VerificationError):
            self.verifier.stitch([pages[0], pages[2]])

    def test_rows_not_prefix_of_proof_leaves_rejected(self):
        # 攻击：页面返回的行键序与证明区间内叶子不一致（跳过首行）。
        page = self.library.first_page(1, self.query, 3)
        reordered_rows = tuple(page.rows[1:]) + (page.rows[0],)
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(_tamper(page, rows=reordered_rows))


class DigestBindingTests(unittest.TestCase):
    def test_leaf_and_internal_digest_functions_are_distinct_domains(self):
        from merkle_range.keys import CompositeKey

        k = key("k", 1)
        leaf_d = leaf_node_digest(k, b"\x01" * 32)
        folded = FoldedNode(
            min_key=k,
            max_key=k,
            leaf_count=1,
            child_digests=(b"\x01" * 32, b"\x02" * 32),
        )
        internal_d = internal_node_digest(folded)
        self.assertNotEqual(leaf_d, internal_d)
        self.assertEqual(len(leaf_d), 32)
        self.assertEqual(len(internal_d), 32)


if __name__ == "__main__":
    unittest.main()
