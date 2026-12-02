"""set_reconcile 的基础单元测试：参数校验、手算密码学、回执去重、
消息视图分列与隐私最小化、打乱可复现性。"""

import json
import math
import os
import random
import sys
import unittest
from dataclasses import fields

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from set_reconcile import (  # noqa: E402
    FirstBatch,
    InvalidMessageError,
    InvalidParameterError,
    Mailbox,
    Party,
    ReplyBatch,
    drive_reconciliation,
    format_views,
    is_prime,
    message_from_dict,
    message_to_dict,
)

# 2^61 - 1，已知 Mersenne 素数；群阶 n = 2^61 - 2。
P_BIG = 2305843009213693951
EA_BIG = 17
EB_BIG = 23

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


def iter_ints(obj):
    """递归收集 JSON 风格结构里的所有整数（用于隐私扫描）。"""
    if isinstance(obj, bool):
        return
    if isinstance(obj, int):
        yield obj
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from iter_ints(value)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for value in obj:
            yield from iter_ints(value)


class TestPrimeValidation(unittest.TestCase):
    def test_known_primes(self):
        for p in (2, 3, 101, 1000003, 2147483647, P_BIG):
            self.assertTrue(is_prime(p), f"{p} 应为素数")

    def test_composites_and_bad_inputs(self):
        for p in (4, 9, 100, 1000001, 2147483646, 0, 1, -7, True, "101"):
            self.assertFalse(is_prime(p))

    def test_party_rejects_non_prime(self):
        with self.assertRaises(InvalidParameterError):
            Party("A", 4, 3, {1: [1]})
        with self.assertRaises(InvalidParameterError):
            Party("A", 100, 3, {1: [1]})


class TestParameterValidation(unittest.TestCase):
    def test_exponent_must_be_coprime_to_group_order(self):
        # p=101, n=100 = 2^2 * 5^2；e=2 / e=10 / e=100 均不互素。
        for bad_e in (0, 2, 10, 25, 100):
            with self.subTest(bad_e=bad_e):
                with self.assertRaises(InvalidParameterError):
                    Party("A", 101, bad_e, {2: [1]})
        # 3 与 7 均与 100 互素，应构造成功。
        Party("A", 101, 3, {2: [1]})
        Party("B", 101, 7, {2: [1]})

    def test_representative_must_be_nonzero_canonical(self):
        with self.assertRaises(InvalidParameterError):
            Party("A", 101, 3, {0: [1]})
        with self.assertRaises(InvalidParameterError):
            Party("A", 101, 3, {101: [1]})  # 模 p 为 0
        with self.assertRaises(InvalidParameterError):
            Party("A", 101, 3, {"1": [1]})

    def test_records_accept_mapping_and_pair_sequence(self):
        a = Party("A", 101, 3, {5: [1, 2], 9: [3]}, rng=random.Random(0))
        b = Party("B", 101, 7, [(5, 7), (5, 8), (13, 9)], rng=random.Random(1))
        self.assertEqual(a.records[5], (1, 2))
        self.assertEqual(b.records[5], (7, 8))
        self.assertEqual(b.representative_count, 2)  # 同标识多行只算一个代表
        self.assertEqual(b.row_count, 3)

    def test_mailbox_rejects_self_and_empty_ids(self):
        mail = Mailbox()
        a = Party("A", 101, 3, {1: [1]})
        batch = a.prepare_first_batch()
        with self.assertRaises(InvalidParameterError):
            mail.post(batch, sender="A", recipient="A")
        with self.assertRaises(InvalidParameterError):
            mail.post(batch, sender="", recipient="B")


class TestHandComputedCrypto(unittest.TestCase):
    """用 p=101 的小样例逐步驱动，并核对可手算的盲化值与对齐关系。"""

    def setUp(self):
        self.p = 101
        self.a = Party("A", self.p, 3, {2: [1001, 1002], 5: [2001, 2002, 2003],
                                       11: [3001]}, rng=random.Random(42))
        self.b = Party("B", self.p, 7, {5: [7, 8], 11: [9], 13: [10, 11]},
                       rng=random.Random(43))
        self.mail = Mailbox()

    def test_exact_blinded_values_and_alignment(self):
        fa = self.a.prepare_first_batch()
        fb = self.b.prepare_first_batch()

        # 仅交换一份代表值：首批长度 = 去重代表数，而非行数。
        self.assertEqual(len(fa.items), self.a.representative_count)
        self.assertEqual(len(fb.items), self.b.representative_count)
        self.assertEqual(self.a.row_count, 6)  # 2 + 3 + 1 行
        self.assertEqual(len(fa.items), 3)

        # 手算：rep=5 经 B 的指数 7 得 5^7 mod 101 = 52。
        # 找到 fb 中与本地 rep=5 对齐的位置需要借助 B 的内部顺序映射；
        # 这里直接验证密码学常量。
        self.assertEqual(pow(5, 7, 101), 52)
        self.assertEqual(pow(9, 7, 101), 13)
        # 交换幂：(5^3)^7 == (5^7)^3 == 16。
        self.assertEqual(pow(pow(5, 3, 101), 7, 101), 16)
        self.assertEqual(pow(pow(5, 7, 101), 3, 101), 16)
        # A 的逆指数 3^{-1} mod 100 = 67：16^67 == 5^7 == 52。
        self.assertEqual(pow(3, -1, 100), 67)
        self.assertEqual(pow(16, 67, 101), 52)

        # 手工接线（不使用高层驱动），模拟消息过网 + JSON 序列化往返。
        env_fa = self.mail.post(fa, sender="A", recipient="B")
        env_fb = self.mail.post(fb, sender="B", recipient="A")
        self.mail.deliver(env_fa)
        self.mail.deliver(env_fb)

        rb = self.b.receive_first_batch(fa)  # B 对 A 首批的回包（B->A）
        qb = self.a.receive_first_batch(fb)  # A 对 B 首批的回包（A->B）

        # 二次幂保持所收批次顺序：长度与顺序对齐。
        self.assertEqual(len(rb.items), len(fa.items))
        self.assertEqual(len(qb.items), len(fb.items))
        for i, v in enumerate(fa.items):
            self.assertEqual(rb.items[i], pow(v, 7, 101))
        for i, v in enumerate(fb.items):
            self.assertEqual(qb.items[i], pow(v, 3, 101))

        # JSON 往返后消息仍可被 Party 接受并得到相同核对结果。
        rb_rt = message_from_dict(json.loads(json.dumps(message_to_dict(rb))))
        qb_rt = message_from_dict(json.loads(json.dumps(message_to_dict(qb))))
        self.assertEqual(rb_rt, rb)
        self.assertEqual(qb_rt, qb)

        ra = self.a.receive_reply(rb_rt)
        rb_result = self.b.receive_reply(qb_rt)

        self.assertEqual(ra.matched_representatives, (5, 11))
        self.assertEqual(ra.row_numbers, (2001, 2002, 2003, 3001))
        self.assertEqual(ra.rows_for(5), (2001, 2002, 2003))
        self.assertEqual(ra.rows_for(11), (3001,))
        self.assertEqual(rb_result.matched_representatives, (5, 11))
        self.assertEqual(rb_result.row_numbers, (7, 8, 9))
        self.assertEqual(rb_result.rows_for(5), (7, 8))
        self.assertEqual(rb_result.rows_for(11), (9,))

    def test_reply_rejects_unknown_ref_and_bad_prime(self):
        fa = self.a.prepare_first_batch()
        fb = self.b.prepare_first_batch()
        rb = self.b.receive_first_batch(fa)
        # A 没有发过 ref 指向的批次（用 B 自己的回包引用一个伪造 id）。
        forged = ReplyBatch(
            receipt_id="x", sender="B", ref_batch_id="does-not-exist",
            prime=101, items=rb.items,
        )
        with self.assertRaises(InvalidMessageError):
            self.a.receive_reply(forged)
        bad_prime = ReplyBatch(
            receipt_id="y", sender="B", ref_batch_id=rb.ref_batch_id,
            prime=97, items=rb.items,
        )
        with self.assertRaises(InvalidMessageError):
            self.a.receive_reply(bad_prime)
        with self.assertRaises(InvalidMessageError):
            self.b.receive_first_batch(
                FirstBatch(batch_id="z", sender="A", prime=97, items=(1, 2))
            )


class TestReceiptAndBatchIdempotency(unittest.TestCase):
    def test_duplicate_reply_is_deduped_by_receipt(self):
        a = Party("A", 101, 3, {5: [1]}, rng=random.Random(5))
        b = Party("B", 101, 7, {5: [2]}, rng=random.Random(6))
        mail = Mailbox()
        fa = a.prepare_first_batch()
        fb = b.prepare_first_batch()
        mail.post(fa, sender="A", recipient="B")
        mail.post(fb, sender="B", recipient="A")
        rb = b.receive_first_batch(fa)
        qb = a.receive_first_batch(fb)

        r1 = a.receive_reply(rb)
        r2 = a.receive_reply(rb)  # 同一回包重复送达
        self.assertFalse(r1.duplicate)
        self.assertTrue(r2.duplicate)
        self.assertEqual(r1.hits, r2.hits)
        self.assertEqual(r1.receipt_id, rb.receipt_id)
        self.assertEqual(a.seen_receipt_ids, (rb.receipt_id,))

        s1 = b.receive_reply(qb)
        s2 = b.receive_reply(qb)
        self.assertTrue(s2.duplicate)
        self.assertEqual(s1.row_numbers, (2,))
        self.assertEqual(s2.row_numbers, (2,))
        self.assertEqual(b.seen_receipt_ids, (qb.receipt_id,))

    def test_duplicate_first_batch_returns_same_reply(self):
        a = Party("A", 101, 3, {1: [1]}, rng=random.Random(7))
        b = Party("B", 101, 7, {1: [2]}, rng=random.Random(8))
        fb = b.prepare_first_batch()
        reply1 = a.receive_first_batch(fb)
        reply2 = a.receive_first_batch(fb)  # 首批重复送达
        self.assertIs(reply1, reply2)
        self.assertEqual(reply1.receipt_id, reply2.receipt_id)
        self.assertEqual(a.processed_batch_ids, (fb.batch_id,))


class TestShuffleDeterminism(unittest.TestCase):
    def test_seeded_rng_reproduces_batch_order_and_tokens(self):
        def make():
            return Party("A", 101, 3, {2: [1], 5: [2], 11: [3], 13: [4]},
                         rng=random.Random(20261203), token_prefix="A-")
        p1 = make()
        p2 = make()
        b1 = p1.prepare_first_batch()
        b2 = p2.prepare_first_batch()
        self.assertEqual(b1.items, b2.items)
        self.assertEqual(b1.batch_id, b2.batch_id)
        self.assertEqual(b1.items, tuple(pow(r, 3, 101) for r in
                         p1._sent_batches[b1.batch_id].position_reps))
        # 打乱确实改变了排序（极小概率与排序一致；本种子下可断言非升序）。
        self.assertNotEqual(
            b1.items, tuple(sorted(b1.items))
        )


class TestMessageVisibilityAndPrivacy(unittest.TestCase):
    def _run(self, **kwargs):
        a = Party("A", P_BIG, EA_BIG, RECORDS_A, rng=random.Random(101))
        b = Party("B", P_BIG, EB_BIG, RECORDS_B, rng=random.Random(202))
        return drive_reconciliation(
            a, b, cross_first_batches=True,
            duplicate_replies=("both",), **kwargs
        )

    def test_views_list_each_party_messages_separately(self):
        run = self._run()
        views = run.views
        self.assertEqual(set(views.keys()), {"A", "B"})

        va, vb = views["A"], views["B"]
        # 每方各发出 2 条（首批 + 回包），收到 3 次投递（含一次重复）。
        self.assertEqual([r.kind for r in va.sent],
                         ["first_batch", "reply_batch"])
        self.assertEqual([r.kind for r in vb.sent],
                         ["first_batch", "reply_batch"])
        self.assertEqual(len(va.received), 3)
        self.assertEqual(len(vb.received), 3)

        # A 收到的消息全部来自 B；B 收到的全部来自 A。
        self.assertTrue(all(r.sender == "B" for r in va.received))
        self.assertTrue(all(r.sender == "A" for r in vb.received))
        # 重复投递记录 attempt 递增且回执号相同。
        reply_records_a = [r for r in va.received if r.kind == "reply_batch"]
        self.assertEqual([r.attempt for r in reply_records_a], [1, 2])
        self.assertEqual(len({r.receipt_id for r in reply_records_a}), 1)

        # 视图文本可生成且同时列出双方与回执号。
        text = format_views(views, max_items=4)
        self.assertIn("机构 A 可见消息", text)
        self.assertIn("机构 B 可见消息", text)
        self.assertIn("receipt_id=", text)
        self.assertIn("重复投递", text)

    def test_wire_messages_contain_no_plaintext_secret_or_rows(self):
        run = self._run()
        # 结构层面：线上消息类型只有盲化值与路由/回执标识字段。
        wire_fields = {f.name for f in fields(FirstBatch)} | \
                      {f.name for f in fields(ReplyBatch)}
        self.assertEqual(
            wire_fields,
            {"batch_id", "sender", "prime", "items",
             "receipt_id", "ref_batch_id"},
        )
        for forbidden in ("records", "row_numbers", "rows", "exponent",
                         "secret", "private_key", "representative"):
            self.assertNotIn(forbidden, wire_fields)

        # 数据层面：所有线上负载中的整数取值，都不等于任何一方的明文
        # 代表值、行号或私有指数（大素数下盲化值为 61 位残差）。
        wire_ints: set[int] = set()
        for env in run.mailbox.envelopes:
            payload = message_to_dict(env.message)
            # 负载必须可 JSON 序列化。
            json.dumps(payload)
            wire_ints.update(iter_ints(payload))

        plaintext_reps = set(RECORDS_A) | set(RECORDS_B)
        all_rows = {row for rows in RECORDS_A.values() for row in rows}
        all_rows |= {row for rows in RECORDS_B.values() for row in rows}
        secrets = {EA_BIG, EB_BIG}

        self.assertFalse(wire_ints & plaintext_reps,
                         "线上消息出现了明文标识代表值")
        self.assertFalse(wire_ints & all_rows,
                         "线上消息出现了本方/对方行号")
        self.assertFalse(wire_ints & secrets,
                         "线上消息出现了私有指数")

        # 持有方本地确实持有这些敏感数据（隔离的另一端）。
        self.assertEqual(run.party_a.exponent, EA_BIG)
        self.assertEqual(run.party_b.exponent, EB_BIG)
        self.assertEqual(run.party_a.records[202], (2020, 2021))
        self.assertEqual(run.party_b.records[404], (40,))

    def test_both_parties_recover_expected_rows_under_cross_and_dup(self):
        run = self._run()
        self.assertEqual(run.result_a.matched_representatives, SHARED_REPS)
        self.assertEqual(run.result_b.matched_representatives, SHARED_REPS)
        self.assertEqual(run.result_a.row_numbers, EXPECTED_A_ROWS)
        self.assertEqual(run.result_b.row_numbers, EXPECTED_B_ROWS)
        # 重复调用不改变结果。
        self.assertEqual(run.calls_a[0].row_numbers, EXPECTED_A_ROWS)
        self.assertEqual(run.calls_a[1].row_numbers, EXPECTED_A_ROWS)
        self.assertTrue(run.calls_a[1].duplicate)
        self.assertTrue(run.calls_b[1].duplicate)


if __name__ == "__main__":
    unittest.main(verbosity=2)
