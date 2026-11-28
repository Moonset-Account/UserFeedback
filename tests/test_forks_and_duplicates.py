"""分叉后继、重复采集与跨分叉补签隔离测试。"""

from __future__ import annotations

import unittest

from terminal_audit_review.models import GapKind
from terminal_audit_review.review import review

from tests._helpers import (
    COUNTER_MAX,
    find_gap,
    gap_map,
    head,
    maintenance,
    make_input,
    tail,
)


class ForkIsolationTest(unittest.TestCase):
    def test_two_fork_successors_are_separate_chains(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        # 同一尾签出现两个不同的替换盘后继（分叉）。
        h_b = head("B", "A", "a9", "E-B")
        h_c = head("C", "A", "a9", "E-C")
        record_b = maintenance("E-B", "A", "B", "a9", h_b)
        # C 分叉没有任何核准记录。

        result = review(
            make_input(
                tails=[t_a], heads=[h_b, h_c], records=[record_b]
            )
        )

        approved = find_gap(result, "d-a9", "head:B")
        insufficient = find_gap(result, "d-a9", "head:C")
        self.assertEqual(GapKind.APPROVED_REPLACEMENT, approved.kind)
        self.assertEqual(GapKind.INSUFFICIENT_EVIDENCE, insufficient.kind)

        # 公共前缀 + 两个分叉 => 两条链，各自携带自己的缺口定性。
        self.assertEqual(2, len(result.chains))
        chain_endings = sorted(
            chain.node_ids[-1].split(":")[1] for chain in result.chains
        )
        self.assertEqual(["B", "C"], chain_endings)
        for chain in result.chains:
            self.assertEqual(1, len(chain.open_gap_ids))

    def test_retroactive_approval_on_other_fork_does_not_change_this_chain(
        self,
    ) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h_b = head("B", "A", "a9", "E-B")
        h_c = head("C", "A", "a9", "E-C")

        # B 分叉被核准（且是事后补签），C 分叉始终没有自己的双签绑定。
        record_b = maintenance(
            "E-B", "A", "B", "a9", h_b, retroactive=True
        )
        result = review(
            make_input(
                tails=[t_a], heads=[h_b, h_c], records=[record_b]
            )
        )

        c_gap = find_gap(result, "d-a9", "head:C")
        b_gap = find_gap(result, "d-a9", "head:B")
        self.assertEqual(GapKind.INSUFFICIENT_EVIDENCE, c_gap.kind)
        self.assertEqual(GapKind.APPROVED_REPLACEMENT, b_gap.kind)

        # 重新跑一次：给 C 也补一份记录，但绑定到 B 的身份，
        # 仍不能改变 C 边证据不足的判断。
        wrong_for_c = maintenance("E-X", "A", "B", "a9", h_b)
        result2 = review(
            make_input(
                tails=[t_a],
                heads=[h_b, h_c],
                records=[record_b, wrong_for_c],
            )
        )
        c_gap2 = find_gap(result2, "d-a9", "head:C")
        self.assertEqual(GapKind.INSUFFICIENT_EVIDENCE, c_gap2.kind)

    def test_deep_fork_enumerates_every_supported_chain(self) -> None:
        # A -> (B, C)，B 之后又有两个同盘尾签，形成 4 条末端路径。
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h_b = head("B", "A", "a9", "E-B")
        h_c = head("C", "A", "a9", "E-C")
        t_b1 = tail("B", 0, 1, "b1", prev="head-B")
        t_b2 = tail("B", 1, 2, "b2", prev="b1")
        t_c1 = tail("C", 0, 1, "c1", prev="head-C")
        rec_b = maintenance("E-B", "A", "B", "a9", h_b)
        rec_c = maintenance("E-C", "A", "C", "a9", h_c)

        result = review(
            make_input(
                tails=[t_a, t_b1, t_b2, t_c1],
                heads=[h_b, h_c],
                records=[rec_b, rec_c],
            )
        )
        # 每条根到叶路径一条链；叶子为 b2 与 c1，共 2 条。
        self.assertEqual(2, len(result.chains))
        leaf_digests = sorted(
            chain.node_ids[-1].split(":")[-1] for chain in result.chains
        )
        self.assertEqual(["d-b2", "d-c1"], leaf_digests)
        # 每条链都恰好含一个核准换盘缺口。
        for chain in result.chains:
            self.assertEqual(1, len(chain.open_gap_ids))


class DuplicateCollectionTest(unittest.TestCase):
    def test_identical_duplicate_tail_is_deduplicated(self) -> None:
        t1 = tail("A", 0, 1, "a1", collections=("collect-1",))
        t2 = tail("A", 0, 1, "a1", collections=("collect-2",))
        result = review(make_input(tails=[t1, t2]))

        # 同内容尾签只产生一个节点、一条单节点链，无虚构缺口。
        self.assertEqual(1, len(result.node_ids))
        self.assertEqual(1, len(result.chains))
        self.assertEqual(0, len(result.gaps))
        self.assertTrue(
            any(f.code == "duplicate_tail_collection" for f in result.findings)
        )

    def test_duplicate_collection_id_with_conflicting_content_flagged(
        self,
    ) -> None:
        t1 = tail("A", 0, 1, "a1", collections=("collect-1",))
        t2 = tail("A", 1, 2, "a2", prev="a1", collections=("collect-1",))
        result = review(make_input(tails=[t1, t2]))

        self.assertTrue(
            any(
                f.code == "duplicate_collection_conflict"
                for f in result.findings
            )
        )
        # 内容不同仍是两个不同节点，正常形成一条同盘边。
        self.assertEqual(2, len(result.node_ids))
        self.assertEqual(1, len(result.gaps))

    def test_identical_duplicate_head_is_deduplicated(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h1 = head("B", "A", "a9", "E1", collections=("hc-1",))
        h2 = head("B", "A", "a9", "E1", collections=("hc-2",))
        record = maintenance("E1", "A", "B", "a9", h1)

        result = review(
            make_input(tails=[t_a], heads=[h1, h2], records=[record])
        )
        head_nodes = [nid for nid in result.node_ids if nid.startswith("head:")]
        self.assertEqual(1, len(head_nodes))
        self.assertTrue(
            any(f.code == "duplicate_head_collection" for f in result.findings)
        )
        # 换盘边只判一次。
        replacement_gaps = [
            g for g in result.gaps if g.kind == GapKind.APPROVED_REPLACEMENT
        ]
        self.assertEqual(1, len(replacement_gaps))

    def test_multiple_distinct_heads_same_disk_flagged(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h1 = head("B", "A", "a9", "E1", new_digest="head-B-1")
        h2 = head("B", "A", "a9", "E2", new_digest="head-B-2")
        result = review(make_input(tails=[t_a], heads=[h1, h2]))
        self.assertTrue(
            any(f.code == "multiple_heads_same_disk" for f in result.findings)
        )
        # 两个不同首签之间不构造同盘边；只有两条尾签->首签的换盘边，
        # 均因缺少各自维护记录而证据不足。
        self.assertEqual(2, len(gap_map(result)))
        self.assertTrue(
            all(
                g.kind == GapKind.INSUFFICIENT_EVIDENCE
                for g in result.gaps
            )
        )

    def test_conflicting_heads_do_not_claim_following_tail(self) -> None:
        # 旧盘尾签缺失 => 两个首签都是悬空；同盘又有一条尾签。
        # 多首签是证据冲突，库不得在冲突起点与尾签之间臆造同盘连续性。
        h1 = head("B", "A", "ghost", "E1", new_digest="head-B-1")
        h2 = head("B", "A", "ghost", "E2", new_digest="head-B-2")
        t_b = tail("B", 0, 1, "b1", prev="head-B-1")
        result = review(make_input(tails=[t_b], heads=[h1, h2]))

        self.assertTrue(
            any(f.code == "multiple_heads_same_disk" for f in result.findings)
        )
        self.assertEqual(2, sum(f.code == "orphan_head" for f in result.findings))
        # 不存在任何同盘边；三个节点各自成链，结论不被静默合并。
        self.assertEqual(0, len(result.gaps))
        self.assertEqual(3, len(result.chains))
        self.assertEqual(3, len(result.node_ids))


if __name__ == "__main__":
    unittest.main()
