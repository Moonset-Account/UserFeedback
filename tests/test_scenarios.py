"""题面要求的场景与边界验证：正常多行动态、两批交叉传输、首批回包重复
送达、空名单 / 单条 / 全重叠 / 全不交，以及随机合成数据的属性核对。"""

import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from set_reconcile import (  # noqa: E402
    Mailbox,
    Party,
    drive_reconciliation,
    reconcile,
)

P_SMALL = 101          # 小素数，便于手算与边界构造
P_MEDIUM = 1000003     # 七位数素数，随机属性测试使用

# 与 test_protocol 相同的主场景数据（大素数，隐私扫描友好）。
P_BIG = 2305843009213693951
EA_BIG, EB_BIG = 17, 23
RECORDS_A = {
    101: [1010, 1011],
    202: [2020, 2021],
    303: [3030],
    404: [4040, 4041, 4042],
}
RECORDS_B = {
    202: [20, 21],
    404: [40],
    505: [5050],
    606: [6060, 6061],
}
EXPECTED_A_ROWS = (2020, 2021, 4040, 4041, 4042)
EXPECTED_B_ROWS = (20, 21, 40)
SHARED_REPS = (202, 404)


class TestHeadlineScenarioMatrix(unittest.TestCase):
    """主场景在 交叉×回包交叉×重复回包 全部组合下结果必须一致。"""

    def _fresh_run(self, cross_first, cross_replies, dup):
        a = Party("A", P_BIG, EA_BIG, RECORDS_A, rng=random.Random(1001))
        b = Party("B", P_BIG, EB_BIG, RECORDS_B, rng=random.Random(2002))
        return drive_reconciliation(
            a, b,
            cross_first_batches=cross_first,
            cross_replies=cross_replies,
            duplicate_replies=(dup,) if dup else (),
        )

    def test_all_delivery_interleavings_give_same_intersection(self):
        dup_choices = (None, "reply_to_a", "reply_to_b", "both")
        combos = 0
        for cross_first in (False, True):
            for cross_replies in (False, True):
                for dup in dup_choices:
                    combos += 1
                    with self.subTest(cross_first=cross_first,
                                       cross_replies=cross_replies, dup=dup):
                        run = self._fresh_run(cross_first, cross_replies, dup)
                        self.assertEqual(run.result_a.matched_representatives,
                                        SHARED_REPS)
                        self.assertEqual(run.result_b.matched_representatives,
                                        SHARED_REPS)
                        self.assertEqual(run.result_a.row_numbers,
                                         EXPECTED_A_ROWS)
                        self.assertEqual(run.result_b.row_numbers,
                                         EXPECTED_B_ROWS)
                        # 重复选项决定调用次数：被选中的回包多一次调用。
                        expected_calls_a = 2 if dup in ("reply_to_a", "both") else 1
                        expected_calls_b = 2 if dup in ("reply_to_b", "both") else 1
                        self.assertEqual(len(run.calls_a), expected_calls_a)
                        self.assertEqual(len(run.calls_b), expected_calls_b)
                        if dup in ("reply_to_a", "both"):
                            self.assertTrue(run.calls_a[1].duplicate)
                        if dup in ("reply_to_b", "both"):
                            self.assertTrue(run.calls_b[1].duplicate)
        self.assertEqual(combos, 16)

    def test_high_level_reconcile_entrypoint(self):
        run = reconcile(
            prime=P_BIG,
            records_a=RECORDS_A,
            records_b=RECORDS_B,
            exponent_a=EA_BIG,
            exponent_b=EB_BIG,
            rng=20261203,
            cross_first_batches=True,
            duplicate_replies=("both",),
        )
        self.assertEqual(run.result_a.row_numbers, EXPECTED_A_ROWS)
        self.assertEqual(run.result_b.row_numbers, EXPECTED_B_ROWS)
        self.assertEqual(len(run.mailbox.envelopes), 4)
        self.assertEqual(len(run.mailbox.events), 6)  # 4 条消息 + 2 次重复投递


class TestExplicitCrossingAndDuplicate(unittest.TestCase):
    """完全手动按题面时序接线：两批交叉到达，首批回包重复送达。"""

    def test_manual_cross_then_duplicate_both_replies(self):
        a = Party("机构甲", P_SMALL, 3,
                  {2: [101, 102], 5: [201, 202, 203], 11: [301]},
                  rng=random.Random(11))
        b = Party("机构乙", P_SMALL, 7,
                  {5: [7, 8], 11: [9], 13: [10, 11]},
                  rng=random.Random(22))
        mail = Mailbox()

        fa = a.prepare_first_batch()
        fb = b.prepare_first_batch()
        env_fa = mail.post(fa, sender=a.party_id, recipient=b.party_id)
        env_fb = mail.post(fb, sender=b.party_id, recipient=a.party_id)

        # 两个批次交叉传输：B 的首批先投递到 A。
        ev1 = mail.deliver(env_fb)
        self.assertEqual((ev1.sender, ev1.recipient), ("机构乙", "机构甲"))
        qb = a.receive_first_batch(fb)          # A 二次取幂 -> A 回给 B
        env_qb = mail.post(qb, sender=a.party_id, recipient=b.party_id)

        # 随后 A 的首批才投递到 B。
        ev2 = mail.deliver(env_fa)
        self.assertEqual((ev2.sender, ev2.recipient), ("机构甲", "机构乙"))
        rb = b.receive_first_batch(fa)          # B 二次取幂 -> B 回给 A
        env_rb = mail.post(rb, sender=b.party_id, recipient=a.party_id)

        # 给 A 的回包首次送达，随后重复送达一次。
        mail.deliver(env_rb)
        ra_first = a.receive_reply(rb)
        dup_event = mail.redeliver(env_rb)
        self.assertEqual(dup_event.attempt, 2)
        ra_dup = a.receive_reply(rb)

        # 给 B 的回包也重复送达一次。
        mail.deliver(env_qb)
        rb_first = b.receive_reply(qb)
        mail.redeliver(env_qb)
        rb_dup = b.receive_reply(qb)

        # 双方都得到各自那一批的交集与全部行号。
        self.assertEqual(ra_first.matched_representatives, (5, 11))
        self.assertEqual(ra_first.row_numbers, (201, 202, 203, 301))
        self.assertEqual(ra_dup.hits, ra_first.hits)
        self.assertTrue(ra_dup.duplicate)
        self.assertEqual(rb_first.matched_representatives, (5, 11))
        self.assertEqual(rb_first.row_numbers, (7, 8, 9))
        self.assertEqual(rb_dup.hits, rb_first.hits)
        self.assertTrue(rb_dup.duplicate)

        # 投递台账：两个回包信封各投递 2 次，两个首批各 1 次。
        self.assertEqual(mail.delivery_count(env_rb.envelope_id), 2)
        self.assertEqual(mail.delivery_count(env_qb.envelope_id), 2)
        self.assertEqual(mail.delivery_count(env_fa.envelope_id), 1)
        self.assertEqual(mail.delivery_count(env_fb.envelope_id), 1)
        # 每方只登记一个一次性回执。
        self.assertEqual(a.seen_receipt_ids, (rb.receipt_id,))
        self.assertEqual(b.seen_receipt_ids, (qb.receipt_id,))
        # 视图按机构 id 分列（中文 id 也可作为路由标识）。
        self.assertEqual(set(mail.views().keys()), {"机构甲", "机构乙"})


class TestBoundaryCases(unittest.TestCase):
    def test_both_lists_empty(self):
        run = reconcile(prime=P_SMALL, records_a={}, records_b={},
                        exponent_a=3, exponent_b=7, rng=1)
        self.assertEqual(run.result_a.hits, ())
        self.assertEqual(run.result_b.hits, ())
        self.assertEqual(run.result_a.row_numbers, ())
        # 空批次仍正常交换，消息 items 为空元组。
        for env in run.mailbox.envelopes:
            self.assertEqual(env.message.items, ())

    def test_one_side_empty(self):
        run = reconcile(prime=P_SMALL, records_a={},
                        records_b={5: [7, 8]},
                        exponent_a=3, exponent_b=7, rng=2)
        self.assertEqual(run.result_a.row_numbers, ())
        self.assertEqual(run.result_b.row_numbers, ())

    def test_single_shared_identifier_single_row(self):
        run = reconcile(prime=P_SMALL,
                        records_a=[(5, 100)],
                        records_b={5: [200]},
                        exponent_a=3, exponent_b=7, rng=3)
        self.assertEqual(run.result_a.matched_representatives, (5,))
        self.assertEqual(run.result_a.row_numbers, (100,))
        self.assertEqual(run.result_b.row_numbers, (200,))

    def test_all_identifiers_overlap_with_multiple_rows(self):
        rec_a = {2: [1, 2], 5: [3, 4, 5], 11: [6]}
        rec_b = {2: [10], 5: [11, 12], 11: [13, 14, 15]}
        run = reconcile(prime=P_SMALL, records_a=rec_a, records_b=rec_b,
                        exponent_a=11, exponent_b=13, rng=4,
                        cross_first_batches=True,
                        duplicate_replies=("both",))
        self.assertEqual(run.result_a.matched_representatives, (2, 5, 11))
        self.assertEqual(run.result_a.row_numbers, (1, 2, 3, 4, 5, 6))
        self.assertEqual(run.result_b.row_numbers, (10, 11, 12, 13, 14, 15))

    def test_all_disjoint(self):
        rec_a = {2: [1], 3: [2], 7: [3]}
        rec_b = {5: [4], 11: [5], 13: [6]}
        run = reconcile(prime=P_SMALL, records_a=rec_a, records_b=rec_b,
                        exponent_a=3, exponent_b=7, rng=5,
                        cross_first_batches=True,
                        duplicate_replies=("reply_to_a",))
        self.assertEqual(run.result_a.hits, ())
        self.assertEqual(run.result_b.hits, ())
        self.assertFalse(run.calls_a[0].duplicate)
        self.assertTrue(run.calls_a[1].duplicate)
        self.assertEqual(len(run.calls_b), 1)

    def test_same_identifier_many_rows_recovered_all(self):
        # 一个标识在 A 侧对应 5 行、B 侧对应 1 行；线上只交换 1 个代表值。
        rows_a = tuple(range(1000, 1005))
        a = Party("A", P_SMALL, 3, {99: rows_a}, rng=random.Random(9))
        b = Party("B", P_SMALL, 7, {99: [42]}, rng=random.Random(10))
        run = drive_reconciliation(a, b)
        self.assertEqual(len(run.mailbox.envelopes[0].message.items), 1)
        self.assertEqual(run.result_a.rows_for(99), rows_a)
        self.assertEqual(run.result_a.row_numbers, rows_a)
        self.assertEqual(run.result_b.row_numbers, (42,))


class TestRandomizedSyntheticProperty(unittest.TestCase):
    """随机合成多组名单 / 互素指数 / 交错与重复开关，对照朴素集合交集。"""

    def test_many_random_trials(self):
        master = random.Random(20261203)
        p = P_MEDIUM
        n = p - 1

        def coprime_exponent():
            while True:
                e = master.randint(2, n - 1)
                if math.gcd(e, n) == 1:
                    return e

        dup_choices = (), ("reply_to_a",), ("reply_to_b",), ("both",)
        for trial in range(120):
            ea = coprime_exponent()
            eb = coprime_exponent()
            universe = master.sample(range(2, 9000), master.randint(1, 14))
            a_reps = [v for v in universe if master.random() < 0.72]
            b_reps = [v for v in universe if master.random() < 0.72]
            if not a_reps:
                a_reps = [universe[0]]
            if not b_reps:
                b_reps = [universe[-1]]

            def make_records(reps):
                records = {}
                for rep in reps:
                    k = master.randint(1, 3)
                    records[rep] = tuple(master.randint(1, 10**7) for _ in range(k))
                return records

            rec_a = make_records(a_reps)
            rec_b = make_records(b_reps)
            shared = sorted(set(rec_a) & set(rec_b))
            expected_rows_a = tuple(sorted(
                {row for rep in shared for row in rec_a[rep]}
            ))
            expected_rows_b = tuple(sorted(
                {row for rep in shared for row in rec_b[rep]}
            ))

            a = Party("A", p, ea, rec_a, rng=random.Random(5000 + trial))
            b = Party("B", p, eb, rec_b, rng=random.Random(9000 + trial))
            run = drive_reconciliation(
                a, b,
                cross_first_batches=master.random() < 0.5,
                cross_replies=master.random() < 0.5,
                duplicate_replies=master.choice(dup_choices),
            )
            with self.subTest(trial=trial, ea=ea, eb=eb):
                self.assertEqual(run.result_a.matched_representatives, tuple(shared))
                self.assertEqual(run.result_b.matched_representatives, tuple(shared))
                self.assertEqual(run.result_a.row_numbers, expected_rows_a)
                self.assertEqual(run.result_b.row_numbers, expected_rows_b)
                # 结果必须与输入的本地行映射完全一致（无遗漏、无多余）。
                for hit in run.result_a.hits:
                    self.assertEqual(hit.row_numbers, rec_a[hit.representative])
                for hit in run.result_b.hits:
                    self.assertEqual(hit.row_numbers, rec_b[hit.representative])


if __name__ == "__main__":
    unittest.main(verbosity=2)
