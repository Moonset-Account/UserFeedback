"""分页续读、凭据绑定与翻页间发布新根的测试。"""

import unittest

from merkle_range import (
    ContinuationToken,
    KeyRange,
    Page,
    TokenError,
    VerificationError,
)
from tests.factories import (
    MAC_KEY,
    OTHER_MAC_KEY,
    build_setup,
    fetch_all,
    key,
    make_row,
    row_keys,
)


class PaginationTests(unittest.TestCase):
    def setUp(self):
        rows = [make_row("k%02d" % i, i) for i in range(10)]
        self.library, self.registry, self.verifier = build_setup(rows)
        self.query = KeyRange(lower=key("k01", 1), upper=key("k08", 8))

    def test_page_starts_immediately_after_previous_last_key(self):
        first = self.library.first_page(1, self.query, 3)
        token = first.continuation
        self.assertEqual(token.last_key, key("k03", 3))
        second = self.library.next_page(1, self.query, 3, token)
        # 本页切片下界严格在上页末键之后，首行紧随。
        self.assertEqual(second.slice_.lower, token.last_key)
        self.assertFalse(second.slice_.lower_inclusive)
        self.assertEqual(second.rows[0].key, key("k04", 4))
        self.verifier.verify_page(second)

    def test_token_binds_root_range_and_last_key(self):
        first = self.library.first_page(1, self.query, 3)
        token = first.continuation
        self.assertEqual(token.prev_root, self.library.root_of(1))
        self.assertEqual(token.query, self.query)
        self.assertEqual(token.prev_version, 1)

    def test_token_tampering_is_detected(self):
        first = self.library.first_page(1, self.query, 3)
        wire = first.continuation.to_wire(MAC_KEY)
        # 翻转一个字节破坏 MAC。
        tampered = wire[:-1] + bytes([wire[-1] ^ 0x01])
        with self.assertRaises(TokenError):
            ContinuationToken.from_wire(tampered, MAC_KEY)
        # 错误密钥同样失败。
        with self.assertRaises(TokenError):
            ContinuationToken.from_wire(wire, OTHER_MAC_KEY)

    def test_token_with_wrong_query_rejected_at_stitch(self):
        first = self.library.first_page(1, self.query, 3)
        other_query = KeyRange(lower=key("k00", 0), upper=key("k09", 9))
        forged = ContinuationToken(
            prev_version=first.continuation.prev_version,
            prev_root=first.continuation.prev_root,
            query=other_query,
            last_key=first.continuation.last_key,
            page_index=0,
        )
        second = self.library.next_page(1, self.query, 3, forged)
        with self.assertRaises(VerificationError):
            self.verifier.stitch([first, second])

    def test_replaying_a_page_is_rejected(self):
        first = self.library.first_page(1, self.query, 3)
        with self.assertRaises(VerificationError):
            self.verifier.stitch([first, first])

    def test_stitch_detects_gap_when_page_index_skips(self):
        first = self.library.first_page(1, self.query, 3)
        second = self.library.next_page(1, self.query, 3, first.continuation)
        # 手工把第二页页序号改成跳过一页。
        skipped = Page(
            version=second.version,
            root=second.root,
            query=second.query,
            slice_=second.slice_,
            rows=second.rows,
            proof=second.proof,
            empty_tree=second.empty_tree,
            page_index=second.page_index + 1,
            tree_min=second.tree_min,
            tree_max=second.tree_max,
            continuation=second.continuation,
        )
        with self.assertRaises(VerificationError):
            self.verifier.stitch([first, skipped])

    def test_full_pagination_stitch_is_gap_free(self):
        pages, rows = fetch_all(
            self.library, self.verifier, 1, self.query, page_size=2
        )
        self.assertEqual(len(pages), 4)  # 8 条命中 / 每页 2 条
        self.assertEqual(
            row_keys(rows), [("k%02d" % i, i) for i in range(1, 9)]
        )

    def test_page_size_larger_than_hits_is_single_terminal_page(self):
        page = self.library.first_page(1, self.query, 1000)
        result = self.verifier.verify_page(page)
        self.assertTrue(result.is_terminal)
        self.assertEqual(len(page.rows), 8)


class NewRootBetweenPagesTests(unittest.TestCase):
    def test_new_root_published_between_pages_each_page_verifies(self):
        rows_v1 = [make_row("k%02d" % i, i) for i in range(10)]
        library, registry, verifier = build_setup(rows_v1, version=1)

        # 第一页基于版本 1。
        query = KeyRange(lower=key("k01", 1), upper=key("k08", 8))
        first = library.first_page(1, query, 3)
        verifier.verify_page(first)

        # 翻页间库发布版本 2：新增一行（不影响既有键的相对顺序）。
        rows_v2 = rows_v1 + [make_row("k12", 12)]
        seal2 = library.publish(2, rows_v2, "2026-12-03T02:00:00Z")
        registry.seal(seal2.version, seal2.root, seal2.issued_at)
        self.assertNotEqual(library.root_of(1), library.root_of(2))

        # 用版本 1 的续读凭据向版本 2 请求下一页。
        second = library.next_page(2, query, 3, first.continuation)
        self.assertEqual(second.version, 2)
        # 每一页凭各自版本根独立验证通过。
        verifier.verify_page(first)
        verifier.verify_page(second)

        # 拼接仍逐页闭合（本场景两版在查询范围内数据一致）。
        pages = [first]
        while pages[-1].continuation is not None:
            token = pages[-1].continuation
            next_version = pages[-1].version  # 后续沿用当前版本
            pages.append(library.next_page(next_version, query, 3, token))
        stitched = verifier.stitch(pages)
        self.assertEqual(
            row_keys(stitched), [("k%02d" % i, i) for i in range(1, 9)]
        )

    def test_unsealed_new_root_is_rejected(self):
        rows_v1 = [make_row("k%02d" % i, i) for i in range(10)]
        library, registry, verifier = build_setup(rows_v1, version=1)
        query = KeyRange()
        first = library.first_page(1, query, 3)
        # 版本 2 只在库内发布，根未交给本单位封存。
        library.publish(2, rows_v1 + [make_row("x", 99)], "2026-12-03T03:00:00Z")
        second = library.next_page(2, query, 3, first.continuation)
        with self.assertRaises(VerificationError):
            verifier.verify_page(second)

    def test_cross_root_stitch_reports_distinct_versions(self):
        rows_v1 = [make_row("k%02d" % i, i) for i in range(6)]
        library, registry, verifier = build_setup(rows_v1, version=1)
        # 版本 2 与版本 1 在查询范围内完全相同，但根不同（加一行范围外行）。
        rows_v2 = rows_v1 + [make_row("zzz", 100)]
        seal2 = library.publish(2, rows_v2, "2026-12-03T04:00:00Z")
        registry.seal(seal2.version, seal2.root, seal2.issued_at)

        query = KeyRange(upper=key("k05", 5))
        first = library.first_page(1, query, 3)
        second = library.next_page(2, query, 3, first.continuation)
        verifier.verify_page(first)
        verifier.verify_page(second)
        stitched = verifier.stitch([first, second])
        self.assertEqual(len(stitched), 6)
        self.assertEqual({p.version for p in (first, second)}, {1, 2})


class WireRoundTripTests(unittest.TestCase):
    def test_page_and_token_wire_roundtrip(self):
        rows = [make_row("k%02d" % i, i) for i in range(8)]
        library, registry, verifier = build_setup(rows)
        query = KeyRange(lower=key("k02", 2), upper=key("k06", 6))
        page = library.first_page(1, query, 2)
        restored = Page.from_wire(page.to_wire(MAC_KEY), MAC_KEY)
        verifier.verify_page(restored)
        self.assertEqual(restored.page_index, 0)
        self.assertEqual(
            restored.continuation.last_key, page.continuation.last_key
        )

    def test_empty_tree_page_roundtrip(self):
        library, registry, verifier = build_setup([], version=3)
        page = library.first_page(3, KeyRange(), 5)
        restored = Page.from_wire(page.to_wire(MAC_KEY), MAC_KEY)
        self.assertTrue(restored.empty_tree)
        verifier.verify_page(restored)


if __name__ == "__main__":
    unittest.main()
