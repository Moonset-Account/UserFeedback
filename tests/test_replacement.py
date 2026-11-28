"""跨盘换盘：已核准、证据不足、悬空首签等测试。"""

from __future__ import annotations

import unittest

from terminal_audit_review.models import GapKind
from terminal_audit_review.review import review

from tests._helpers import (
    COUNTER_MAX,
    find_gap,
    head,
    maintenance,
    make_input,
    tail,
)


def _approved_setup():
    """A 盘尾签 -> 核准换盘 -> B 盘首签及一条同盘延续。"""
    t_a = tail("A", 0, COUNTER_MAX, "a9")
    h_b = head("B", "A", "a9", "E1")
    record = maintenance("E1", "A", "B", "a9", h_b)
    t_b = tail("B", 0, 1, "b1", prev="head-B")
    return t_a, h_b, record, t_b


class ReplacementTest(unittest.TestCase):
    def test_approved_replacement_binds_both_identities(self) -> None:
        t_a, h_b, record, t_b = _approved_setup()
        result = review(
            make_input(tails=[t_a, t_b], heads=[h_b], records=[record])
        )

        gap = find_gap(result, "d-a9", "head:B")
        self.assertEqual(GapKind.APPROVED_REPLACEMENT, gap.kind)
        self.assertEqual("E1", gap.maintenance_event_id)
        self.assertFalse(gap.retroactive)
        self.assertTrue(gap.is_open)

        # 新盘首签 -> 第一条尾签是同盘连续，不被当作换盘。
        cont = find_gap(result, "head-B", "d-b1")
        self.assertEqual(GapKind.CONTINUOUS, cont.kind)

        # 完整链只有一条，开放缺口只有核准换盘那一步。
        self.assertEqual(1, len(result.chains))
        self.assertEqual([gap], [g for g in result.gaps if g.is_open])

    def test_wrap_and_reset_near_zero_are_distinguished(self) -> None:
        # A 盘在最大值处正常回绕到 0；同时一次核准换盘的新盘也从 0 开始。
        t_a9 = tail("A", 0, COUNTER_MAX, "a9")
        t_a10 = tail("A", 1, 0, "a10", prev="a9")
        h_b = head("B", "A", "a10", "E1")
        record = maintenance("E1", "A", "B", "a10", h_b)

        result = review(
            make_input(tails=[t_a9, t_a10], heads=[h_b], records=[record])
        )
        wrap = find_gap(result, "d-a9", "d-a10")
        reset = find_gap(result, "d-a10", "head:B")
        self.assertEqual(GapKind.NORMAL_WRAP, wrap.kind)
        self.assertEqual(GapKind.APPROVED_REPLACEMENT, reset.kind)

    def test_missing_maintenance_is_insufficient(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h_b = head("B", "A", "a9", "E-MISSING")
        result = review(make_input(tails=[t_a], heads=[h_b], records=[]))

        gap = find_gap(result, "d-a9", "head:B")
        self.assertEqual(GapKind.INSUFFICIENT_EVIDENCE, gap.kind)
        self.assertIn("维护记录 E-MISSING 缺失", gap.reason)

    def test_wrong_head_digest_in_maintenance_is_insufficient(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h_b = head("B", "A", "a9", "E1")
        # 维护记录绑定的新盘首签摘要与实际首签不一致。
        record = maintenance("E1", "A", "B", "a9", h_b)
        object.__setattr__(record, "new_head_digest", "d-wrong-head")

        result = review(
            make_input(tails=[t_a], heads=[h_b], records=[record])
        )
        gap = find_gap(result, "d-a9", "head:B")
        self.assertEqual(GapKind.INSUFFICIENT_EVIDENCE, gap.kind)
        self.assertIn("新盘首签摘要", gap.reason)

    def test_wrong_old_disk_claim_is_insufficient(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        # 首签引用了 A 盘尾签摘要，却声称旧盘是 Z。
        h_b = head("B", "Z", "a9", "E1")
        record = maintenance("E1", "Z", "B", "a9", h_b)
        result = review(
            make_input(tails=[t_a], heads=[h_b], records=[record])
        )
        gap = find_gap(result, "d-a9", "head:B")
        self.assertEqual(GapKind.INSUFFICIENT_EVIDENCE, gap.kind)
        self.assertIn("旧盘", gap.reason)

    def test_nonzero_head_counter_is_insufficient(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h_b = head("B", "A", "a9", "E1", counter=3)
        record = maintenance("E1", "A", "B", "a9", h_b)
        result = review(
            make_input(tails=[t_a], heads=[h_b], records=[record])
        )
        gap = find_gap(result, "d-a9", "head:B")
        self.assertEqual(GapKind.INSUFFICIENT_EVIDENCE, gap.kind)
        self.assertIn("应从 0 开始", gap.reason)

    def test_wrong_old_tail_digest_binding_is_insufficient(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h_b = head("B", "A", "a9", "E1")
        record = maintenance("E1", "A", "B", "a9", h_b)
        object.__setattr__(record, "old_tail_digest", "d-other-tail")

        result = review(
            make_input(tails=[t_a], heads=[h_b], records=[record])
        )
        gap = find_gap(result, "d-a9", "head:B")
        self.assertEqual(GapKind.INSUFFICIENT_EVIDENCE, gap.kind)
        self.assertIn("旧盘尾签摘要", gap.reason)

    def test_orphan_head_is_flagged_and_kept_as_root(self) -> None:
        h_b = head("B", "A", "ghost-tail", "E1")
        result = review(make_input(heads=[h_b]))

        self.assertTrue(any(f.code == "orphan_head" for f in result.findings))
        # 悬空首签自身构成一条只有一个节点的链，不虚构换盘缺口。
        self.assertEqual(1, len(result.chains))
        self.assertEqual((), result.chains[0].gap_ids)
        self.assertEqual(0, len(result.gaps))

    def test_approved_gap_survives_retroactive_flag(self) -> None:
        t_a = tail("A", 0, COUNTER_MAX, "a9")
        h_b = head("B", "A", "a9", "E1")
        record = maintenance("E1", "A", "B", "a9", h_b, retroactive=True)
        result = review(
            make_input(tails=[t_a], heads=[h_b], records=[record])
        )
        gap = find_gap(result, "d-a9", "head:B")
        self.assertEqual(GapKind.APPROVED_REPLACEMENT, gap.kind)
        self.assertTrue(gap.retroactive)


if __name__ == "__main__":
    unittest.main()
