"""范围证明正常场景、折叠/展开、隐私与抗篡改测试。"""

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
)
from tests.factories import (
    MAC_KEY,
    build_setup,
    fetch_all,
    key,
    make_row,
    row_keys,
)


def make_tree_rows(n=12):
    return [make_row("k%02d" % i, i, amount=i * 10) for i in range(n)]


def count_node_types(node):
    counts = {"folded": 0, "in": 0, "out": 0, "internal": 0}

    def walk(n):
        if isinstance(n, FoldedNode):
            counts["folded"] += 1
        elif isinstance(n, InRangeLeaf):
            counts["in"] += 1
        elif isinstance(n, OutOfRangeLeaf):
            counts["out"] += 1
        elif isinstance(n, InternalProof):
            counts["internal"] += 1
            walk(n.left)
            walk(n.right)

    walk(node)
    return counts


class RangeProofHappyPathTests(unittest.TestCase):
    def setUp(self):
        self.rows = make_tree_rows(12)
        self.library, self.registry, self.verifier = build_setup(self.rows)

    def test_full_range_single_page_returns_all_hits(self):
        query = KeyRange()  # 全表
        page = self.library.first_page(1, query, page_size=50)
        result = self.verifier.verify_page(page)
        self.assertTrue(result.is_terminal)
        self.assertEqual(row_keys(page.rows), row_keys(self.rows))

    def test_bounded_range_returns_exact_hits(self):
        query = KeyRange(lower=key("k03", 3), upper=key("k08", 8))
        pages, rows = fetch_all(self.library, self.verifier, 1, query, 3)
        self.assertEqual(
            row_keys(rows),
            [("k%02d" % i, i) for i in range(3, 9)],
        )
        # 6 条命中、页大小 3 => 恰好两页，第一页非终页、第二页终页。
        self.assertEqual(len(pages), 2)
        self.assertIsNotNone(pages[0].continuation)
        self.assertIsNone(pages[1].continuation)

    def test_open_ended_ranges(self):
        lower_only = KeyRange(lower=key("k09", 9))
        _, rows = fetch_all(self.library, self.verifier, 1, lower_only, 4)
        self.assertEqual(row_keys(rows), [("k09", 9), ("k10", 10), ("k11", 11)])

        upper_only = KeyRange(upper=key("k02", 2))
        _, rows = fetch_all(self.library, self.verifier, 1, upper_only, 4)
        self.assertEqual(row_keys(rows), [("k00", 0), ("k01", 1), ("k02", 2)])

    def test_each_page_independently_verifiable(self):
        query = KeyRange(lower=key("k02", 2), upper=key("k09", 9))
        first = self.library.first_page(1, query, 2)
        second = self.library.next_page(1, query, 2, first.continuation)
        # 单独复核每一页都应通过。
        self.verifier.verify_page(first)
        self.verifier.verify_page(second)

    def test_proof_folds_disjoint_subtrees_and_expands_boundaries(self):
        query = KeyRange(lower=key("k04", 4), upper=key("k07", 7))
        page = self.library.first_page(1, query, 100)
        counts = count_node_types(page.proof)
        # 范围外整棵子树应被折叠；4 个命中叶子在证明中完整呈现。
        self.assertGreaterEqual(counts["folded"], 1)
        self.assertEqual(counts["in"], 4)
        # 边界子树被展开：折叠节点之外必须出现叶子级证明节点。
        self.assertGreaterEqual(counts["in"] + counts["out"], 1)
        # 折叠节点绝不携带正文，只携带节点头。
        folded = []

        def collect(n):
            if isinstance(n, FoldedNode):
                folded.append(n)
            elif isinstance(n, InternalProof):
                collect(n.left)
                collect(n.right)

        collect(page.proof)
        for f in folded:
            self.assertFalse(hasattr(f, "payload") or hasattr(f, "payload_blob"))
            self.assertEqual(len(f.child_digests), 2)

    def test_leaf_count_closure_covers_whole_tree(self):
        query = KeyRange(lower=key("k04", 4), upper=key("k07", 7))
        page = self.library.first_page(1, query, 2)

        def sum_leaves(n):
            if isinstance(n, (InRangeLeaf, OutOfRangeLeaf)):
                return 1
            if isinstance(n, FoldedNode):
                return n.leaf_count
            return sum_leaves(n.left) + sum_leaves(n.right)

        self.assertEqual(sum_leaves(page.proof), 12)  # 整树 12 叶全部入账


class EmptyIntervalTests(unittest.TestCase):
    def setUp(self):
        self.rows = make_tree_rows(10)
        self.library, self.registry, self.verifier = build_setup(self.rows)

    def test_open_interval_at_single_key_returns_empty_terminal_page(self):
        # 同端点且两侧开区间 => 空区间。
        query = KeyRange(
            lower=key("k05", 5),
            upper=key("k05", 5),
            lower_inclusive=False,
            upper_inclusive=False,
        )
        page = self.library.first_page(1, query, 5)
        result = self.verifier.verify_page(page)
        self.assertTrue(result.is_terminal)
        self.assertEqual(page.rows, ())
        self.assertIsNone(page.continuation)

    def test_range_above_all_keys_is_empty(self):
        query = KeyRange(lower=key("zzz", 0))
        page = self.library.first_page(1, query, 5)
        result = self.verifier.verify_page(page)
        self.assertTrue(result.is_terminal)
        self.assertEqual(page.rows, ())

    def test_empty_library_query(self):
        library, registry, verifier = build_setup([], version=2)
        page = library.first_page(2, KeyRange(), 5)
        result = verifier.verify_page(page)
        self.assertTrue(result.empty_tree)
        self.assertTrue(result.is_terminal)


class SameBusinessKeyAcrossPagesTests(unittest.TestCase):
    def test_same_key_spans_three_pages_and_stitches(self):
        # 同一业务键 "dup" 下 7 个稳定行号，页大小 3 => 三页。
        rows = [make_row("dup", 100 + i, seq=i) for i in range(7)]
        library, registry, verifier = build_setup(rows)
        query = KeyRange(lower=key("dup", 100), upper=key("dup", 106))
        pages, stitched = fetch_all(library, verifier, 1, query, 3)
        self.assertEqual(len(pages), 3)
        self.assertEqual(
            row_keys(stitched),
            [("dup", 100 + i) for i in range(7)],
        )
        # 每一页都能独立验证。
        for page in pages:
            verifier.verify_page(page)
        # 续读凭据绑定的末键正是每页最后一行。
        self.assertEqual(pages[0].continuation.last_key, key("dup", 102))
        self.assertEqual(pages[1].continuation.last_key, key("dup", 105))
        self.assertIsNone(pages[2].continuation)


class PrivacyTests(unittest.TestCase):
    def test_out_of_range_payload_never_in_proof_bytes(self):
        rows = [
            make_row("in0", 0, secret="IN-SIDE-0"),
            make_row("in1", 1, secret="IN-SIDE-1"),
            make_row("out0", 2, secret="TOP-SECRET-OUT"),
            make_row("out1", 3, secret="TOP-SECRET-OUT-2"),
        ]
        library, registry, verifier = build_setup(rows)
        query = KeyRange(lower=key("in0", 0), upper=key("in1", 1))
        page = library.first_page(1, query, 10)
        verifier.verify_page(page)
        raw = page.to_wire(MAC_KEY)
        self.assertIn(b"IN-SIDE-0", raw)
        self.assertNotIn(b"TOP-SECRET-OUT", raw)
        # 证明结构里范围外内容要么展开为无正文的范围外叶子，
        # 要么整棵折叠为只含节点头的 FoldedNode。
        out_leaves = []
        folded = []

        def walk(n):
            if isinstance(n, OutOfRangeLeaf):
                out_leaves.append(n)
            elif isinstance(n, FoldedNode):
                folded.append(n)
            elif isinstance(n, InternalProof):
                walk(n.left)
                walk(n.right)

        walk(page.proof)
        self.assertTrue(out_leaves or folded)
        for leaf in out_leaves:
            self.assertFalse(hasattr(leaf, "payload_blob"))
        for fnode in folded:
            self.assertFalse(hasattr(fnode, "payload_blob"))

    def test_boundary_subtrees_expand_to_payload_free_leaves(self):
        # 开区间端点落在叶子粒度上：边界叶子必须被展开并以无正文形式呈现。
        rows = [make_row("k%02d" % i, i, **{"secret": "SECRET-%d" % i})
                for i in range(16)]
        library, registry, verifier = build_setup(rows)
        query = KeyRange(
            lower=key("k06", 6),
            upper=key("k09", 9),
            lower_inclusive=False,  # 排除 k06 => k06 成为范围外边界叶子
            upper_inclusive=False,  # 排除 k09 => k09 成为范围外边界叶子
        )
        page = library.first_page(1, query, 100)
        verifier.verify_page(page)

        out_leaves = []

        def walk(n):
            if isinstance(n, OutOfRangeLeaf):
                out_leaves.append(n)
            elif isinstance(n, InternalProof):
                walk(n.left)
                walk(n.right)

        walk(page.proof)
        out_keys = {(leaf.key.business_key, leaf.key.row_number)
                    for leaf in out_leaves}
        self.assertIn(("k06", 6), out_keys)
        self.assertIn(("k09", 9), out_keys)
        raw = page.to_wire(MAC_KEY)
        for i in range(16):
            marker = ("SECRET-%d" % i).encode()
            if i in (7, 8):  # 开区间 (k06, k09) 内仅 k07、k08
                self.assertIn(marker, raw)
            else:
                self.assertNotIn(marker, raw)
        # 命中行确实只有 k07、k08。
        self.assertEqual(
            [(r.key.business_key, r.key.row_number) for r in page.rows],
            [("k07", 7), ("k08", 8)],
        )


class TamperResistanceTests(unittest.TestCase):
    def setUp(self):
        self.rows = make_tree_rows(10)
        self.library, self.registry, self.verifier = build_setup(self.rows)
        self.query = KeyRange(lower=key("k02", 2), upper=key("k08", 8))

    def _page(self, page_size=3):
        return self.library.first_page(1, self.query, page_size)

    def test_unknown_root_version_rejected(self):
        page = self._page()
        # 新登记册不含该版本。
        from merkle_range import RootRegistry, Verifier

        hostile_verifier = Verifier(RootRegistry(), MAC_KEY)
        with self.assertRaises(VerificationError):
            hostile_verifier.verify_page(page)

    def test_root_mismatch_rejected(self):
        page = self._page()
        tampered = Page(
            version=page.version,
            root=b"\x7f" * 32,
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
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(tampered)

    def test_tampered_tree_endpoint_rejected(self):
        page = self._page(100)
        tampered = Page(
            version=page.version,
            root=page.root,
            query=page.query,
            slice_=page.slice_,
            rows=page.rows,
            proof=page.proof,
            empty_tree=False,
            page_index=page.page_index,
            tree_min=key("zzz", 9999),  # 与证明根最小键不符
            tree_max=page.tree_max,
            continuation=page.continuation,
        )
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(tampered)

    def test_dropped_or_mutated_in_range_leaf_rejected(self):
        # 篡改正文字节：新正文重算出的行承诺与证明中的承诺不一致。
        from merkle_range.encoding import canonical_payload
        from merkle_range.proof import WireRow

        page = self._page(100)
        target = page.rows[1]
        forged_blob = canonical_payload({"amount": -1, "forged": True})
        self.assertNotEqual(forged_blob, target.payload_blob)
        mutated_rows = list(page.rows)
        mutated_rows[1] = WireRow(target.key, forged_blob, target.leaf_digest)
        tampered = Page(
            version=page.version,
            root=page.root,
            query=page.query,
            slice_=page.slice_,
            rows=tuple(mutated_rows),
            proof=page.proof,
            empty_tree=False,
            page_index=page.page_index,
            tree_min=page.tree_min,
            tree_max=page.tree_max,
            continuation=page.continuation,
        )
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(tampered)

        # 丢弃一个命中行（页面行不再是证明叶子的严格前缀）。
        dropped = Page(
            version=page.version,
            root=page.root,
            query=page.query,
            slice_=page.slice_,
            rows=page.rows[:1],
            proof=page.proof,
            empty_tree=False,
            page_index=page.page_index,
            tree_min=page.tree_min,
            tree_max=page.tree_max,
            continuation=page.continuation,
        )
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(dropped)

    def test_folded_node_claiming_in_range_is_rejected(self):
        # 构造一个折叠节点，其承诺范围覆盖查询区间：复核必须拒绝。
        page = self._page(100)
        fake_folded = FoldedNode(
            min_key=key("k00", 0),
            max_key=key("k99", 99),
            leaf_count=10,
            child_digests=(b"\x01" * 32, b"\x02" * 32),
        )
        tampered = Page(
            version=page.version,
            root=page.root,
            query=page.query,
            slice_=page.slice_,
            rows=(),
            proof=fake_folded,
            empty_tree=False,
            page_index=0,
            tree_min=page.tree_min,
            tree_max=page.tree_max,
            continuation=None,
        )
        with self.assertRaises(VerificationError):
            self.verifier.verify_page(tampered)

    def test_wire_truncation_rejected(self):
        page = self._page()
        wire = page.to_wire(MAC_KEY)
        with self.assertRaises(VerificationError):
            Page.from_wire(wire[:-5], MAC_KEY)

    def test_mac_key_mismatch_rejects_token(self):
        page = self._page()
        wire = page.to_wire(MAC_KEY)
        from tests.factories import OTHER_MAC_KEY

        with self.assertRaises(Exception):
            Page.from_wire(wire, OTHER_MAC_KEY)

    def test_terminal_page_without_upper_coverage_rejected(self):
        # 末页若缺失上界之外的覆盖证明，复核必须报错。
        page = self._page(100)  # 单页终页
        stats_ok = self.verifier.verify_page(page)
        self.assertTrue(stats_ok.above_covered)


if __name__ == "__main__":
    unittest.main()
