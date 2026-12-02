"""replicated_tree 的本地合成数据测试。

运行：python3 -m unittest discover -s tests -v
"""

import random
import unittest

from replicated_tree import (
    Move,
    Outcome,
    ReconcileResult,
    Replica,
    Withdrawal,
    is_tree,
    reconcile,
)
from replicated_tree.engine import (
    APPLIED,
    BLOCKED_CYCLE,
    PENDING,
    SKIPPED_CYCLE,
    WITHDRAWN,
)


def base_tree():
    """r 为根，a/b/c/d 均为 r 的直接子节点。"""
    return {"r": None, "a": "r", "b": "r", "c": "r", "d": "r"}


class InitialTreeValidationTest(unittest.TestCase):
    def test_valid_tree_accepted(self):
        replica = Replica({"r": None, "a": "r", "b": "a"})
        result = replica.snapshot()
        self.assertEqual(result.parents, {"r": None, "a": "r", "b": "a"})
        self.assertEqual(result.replay_order, ())

    def test_forest_rejected(self):
        with self.assertRaises(ValueError):
            Replica({"r1": None, "r2": None, "a": "r1"})

    def test_cycle_rejected(self):
        with self.assertRaises(ValueError):
            Replica({"a": "b", "b": "a"})

    def test_unknown_parent_rejected(self):
        with self.assertRaises(ValueError):
            Replica({"a": "ghost"})

    def test_empty_tree_rejected(self):
        with self.assertRaises(ValueError):
            Replica({})


class ReplayOrderingTest(unittest.TestCase):
    def test_basic_move_applied(self):
        replica = Replica(base_tree())
        replica.deliver(Move("m1", "a", "b", 1))
        result = replica.snapshot()

        self.assertEqual(result.parents["a"], "b")
        self.assertEqual(result.replay_order, ("m1",))
        outcome = result.outcomes["m1"]
        self.assertEqual(outcome.status, APPLIED)
        self.assertTrue(is_tree(result.parents))

    def test_dependency_order_beats_sort_key(self):
        # B 的排序键更小，但依赖 A：A 必须先重放。
        replica = Replica(base_tree())
        replica.deliver(Move("A", "a", "b", sort_key=10))
        replica.deliver(Move("B", "b", "c", sort_key=1, deps=frozenset({"A"})))
        result = replica.snapshot()

        self.assertEqual(result.replay_order, ("A", "B"))
        self.assertEqual(
            [result.outcomes[op].status for op in result.replay_order],
            [APPLIED, APPLIED],
        )

    def test_sort_key_then_op_id_tiebreak(self):
        replica = Replica(base_tree())
        replica.deliver(Move("low", "a", "b", sort_key=1))
        replica.deliver(Move("high", "c", "d", sort_key=9))
        result = replica.snapshot()
        self.assertEqual(result.replay_order, ("low", "high"))

        # 排序键相同 → 操作编号字典序兜底，顺序仍唯一。
        replica = Replica(base_tree())
        replica.deliver(Move("zeta", "a", "b", sort_key=5))
        replica.deliver(Move("alpha", "c", "d", sort_key=5))
        result = replica.snapshot()
        self.assertEqual(result.replay_order, ("alpha", "zeta"))

    def test_string_sort_keys_supported(self):
        replica = Replica(base_tree())
        replica.deliver(Move("m1", "a", "b", sort_key="z"))
        replica.deliver(Move("m2", "c", "d", sort_key="a"))
        self.assertEqual(replica.snapshot().replay_order, ("m2", "m1"))


class StagingTest(unittest.TestCase):
    def test_missing_predecessor_is_staged_then_released(self):
        replica = Replica(base_tree())
        replica.deliver(Move("B", "b", "c", sort_key=1, deps=frozenset({"A"})))

        staged = replica.snapshot()
        self.assertEqual(staged.outcomes["B"].status, PENDING)
        self.assertIn("A", staged.outcomes["B"].reason)
        # 暂存移动不改变树，也不进入重放序列。
        self.assertEqual(staged.replay_order, ())
        self.assertEqual(staged.parents, base_tree())
        self.assertTrue(replica.is_pending("B"))

        replica.deliver(Move("A", "a", "b", sort_key=0))
        settled = replica.snapshot()
        self.assertEqual(settled.replay_order, ("A", "B"))
        self.assertEqual(settled.outcomes["B"].status, APPLIED)
        self.assertFalse(replica.is_pending("B"))

    def test_transitive_pending(self):
        # C 依赖 B，B 依赖 A；A 缺失时 B、C 都暂存。
        replica = Replica(base_tree())
        replica.deliver(Move("B", "b", "c", 1, deps=frozenset({"A"})))
        replica.deliver(Move("C", "c", "d", 1, deps=frozenset({"B"})))

        result = replica.snapshot()
        self.assertEqual(result.outcomes["B"].status, PENDING)
        self.assertEqual(result.outcomes["C"].status, PENDING)
        self.assertIn("传递", result.outcomes["C"].reason)

        replica.deliver(Move("A", "a", "b", 0))
        result = replica.snapshot()
        self.assertEqual(result.replay_order, ("A", "B", "C"))
        self.assertTrue(
            all(o.status == APPLIED for o in result.outcomes.values())
        )

    def test_dependency_on_withdrawn_op_does_not_block(self):
        replica = Replica(base_tree())
        # 撤回先到，被依赖的移动 A 永远不到达；B 不应被阻塞。
        replica.deliver(Withdrawal("A"))
        replica.deliver(Move("B", "b", "c", 1, deps=frozenset({"A"})))
        result = replica.snapshot()
        self.assertEqual(result.replay_order, ("B",))
        self.assertEqual(result.outcomes["B"].status, APPLIED)
        self.assertIn("A", result.withdrawals)

        # A 之后到达：立即按撤回处理。
        replica.deliver(Move("A", "a", "b", 0))
        result = replica.snapshot()
        self.assertEqual(result.outcomes["A"].status, WITHDRAWN)
        self.assertEqual(result.replay_order, ("B",))


class WithdrawalTest(unittest.TestCase):
    def test_withdrawal_before_move_arrives(self):
        replica = Replica(base_tree())
        replica.deliver(Withdrawal("m1"))
        self.assertIn("m1", replica.withdrawn_op_ids)

        replica.deliver(Move("m1", "a", "b", 1))
        result = replica.snapshot()
        self.assertEqual(result.outcomes["m1"].status, WITHDRAWN)
        self.assertEqual(result.replay_order, ())
        self.assertEqual(result.parents, base_tree())

    def test_withdrawal_revives_previously_skipped_move(self):
        """题面核心交错：后到撤回让先前因环跳过的移动变得有效。"""
        replica = Replica(base_tree())
        m1 = Move("m1", "a", "b", sort_key=1)       # a 挂到 b 下
        m2 = Move("m2", "b", "a", sort_key=2)       # b 挂到 a 下：此时成环
        replica.deliver_batch([m1, m2])

        first = replica.snapshot()
        self.assertEqual(first.outcomes["m1"].status, APPLIED)
        self.assertEqual(first.outcomes["m2"].status, SKIPPED_CYCLE)
        self.assertEqual(first.parents["a"], "b")
        self.assertEqual(first.parents["b"], "r")
        self.assertTrue(is_tree(first.parents))

        # 撤回 m1 后整体重放：m2 不再成环，复活生效。
        replica.deliver(Withdrawal("m1"))
        second = replica.snapshot()
        self.assertEqual(second.outcomes["m1"].status, WITHDRAWN)
        self.assertEqual(second.outcomes["m2"].status, APPLIED)
        self.assertEqual(second.replay_order, ("m2",))
        self.assertEqual(second.parents["b"], "a")
        self.assertEqual(second.parents["a"], "r")
        self.assertTrue(is_tree(second.parents))

    def test_withdrawal_revives_when_messages_arrive_interleaved(self):
        """同一复活场景，但撤回在 m2 到达之前到：任何时刻结论一致。"""
        replica = Replica(base_tree())
        replica.deliver(Move("m1", "a", "b", 1))
        replica.deliver(Withdrawal("m1"))
        self.assertEqual(
            replica.snapshot().outcomes["m1"].status, WITHDRAWN
        )
        replica.deliver(Move("m2", "b", "a", 2))
        result = replica.snapshot()
        self.assertEqual(result.outcomes["m2"].status, APPLIED)
        self.assertEqual(result.parents["b"], "a")

    def test_duplicate_withdrawal_is_idempotent(self):
        replica = Replica(base_tree())
        replica.deliver_batch([Withdrawal("m1"), Withdrawal("m1")])
        replica.deliver(Move("m1", "a", "b", 1))
        result = replica.snapshot()
        self.assertEqual(result.outcomes["m1"].status, WITHDRAWN)
        self.assertEqual(result.withdrawals, frozenset({"m1"}))


class CycleSkipTest(unittest.TestCase):
    def test_self_parent_skipped(self):
        replica = Replica(base_tree())
        replica.deliver(Move("m1", "a", "a", 1))
        result = replica.snapshot()
        self.assertEqual(result.outcomes["m1"].status, SKIPPED_CYCLE)
        self.assertEqual(result.parents["a"], "r")

    def test_move_ancestor_under_descendant_skipped(self):
        initial = {"r": None, "a": "r", "b": "a", "c": "b"}
        replica = Replica(initial)
        # 把祖先 a 挂到孙子 c 下：成环，跳过。
        replica.deliver(Move("m1", "a", "c", 1))
        result = replica.snapshot()
        self.assertEqual(result.outcomes["m1"].status, SKIPPED_CYCLE)
        self.assertEqual(result.parents, initial)

    def test_skipped_move_does_not_block_dependents(self):
        # 被跳过的移动仍然"发生过"，其后续移动照常重放。
        replica = Replica(base_tree())
        replica.deliver(Move("cyc", "a", "a", 1))
        replica.deliver(Move("ok", "c", "d", 2, deps=frozenset({"cyc"})))
        result = replica.snapshot()
        self.assertEqual(result.replay_order, ("cyc", "ok"))
        self.assertEqual(result.outcomes["cyc"].status, SKIPPED_CYCLE)
        self.assertEqual(result.outcomes["ok"].status, APPLIED)


class DedupAndValidationTest(unittest.TestCase):
    def test_duplicate_move_merged_by_op_id(self):
        replica = Replica(base_tree())
        replica.deliver(Move("m1", "a", "b", 1))
        # 重复传输（内容相同）：只保留一份。
        replica.deliver(Move("m1", "a", "b", 1))
        result = replica.snapshot()
        self.assertEqual(set(result.outcomes), {"m1"})
        self.assertEqual(result.replay_order, ("m1",))
        self.assertEqual(replica.known_op_ids, frozenset({"m1"}))

    def test_unknown_node_rejected(self):
        replica = Replica(base_tree())
        with self.assertRaises(ValueError):
            replica.deliver(Move("m1", "ghost", "b", 1))
        with self.assertRaises(ValueError):
            replica.deliver(Move("m2", "a", "ghost", 1))

    def test_bad_message_type_rejected(self):
        replica = Replica(base_tree())
        with self.assertRaises(TypeError):
            replica.deliver("not-a-message")

    def test_invalid_move_fields_rejected(self):
        with self.assertRaises(ValueError):
            Move("", "a", "b", 1)
        with self.assertRaises(ValueError):
            Move("m1", "a", "b", 1, deps=[""])


class DependencyCycleTest(unittest.TestCase):
    def test_circular_dependencies_blocked(self):
        replica = Replica(base_tree())
        replica.deliver(Move("A", "a", "b", 1, deps=frozenset({"B"})))
        replica.deliver(Move("B", "b", "c", 2, deps=frozenset({"A"})))
        result = replica.snapshot()
        self.assertEqual(result.replay_order, ())
        self.assertEqual(result.outcomes["A"].status, BLOCKED_CYCLE)
        self.assertEqual(result.outcomes["B"].status, BLOCKED_CYCLE)
        self.assertTrue(is_tree(result.parents))

    def test_self_dependency_blocked(self):
        replica = Replica(base_tree())
        replica.deliver(Move("A", "a", "b", 1, deps=frozenset({"A"})))
        result = replica.snapshot()
        self.assertEqual(result.outcomes["A"].status, BLOCKED_CYCLE)
        self.assertFalse(replica.is_pending("A"))


class ConvergenceTest(unittest.TestCase):
    def _message_set(self):
        m1 = Move("m1", "a", "b", sort_key=5)
        m2 = Move("m2", "b", "c", sort_key=2, deps=frozenset({"m1"}))
        m3 = Move("m3", "c", "d", sort_key=9)
        m4 = Move("m4", "d", "a", sort_key=1)
        w1 = Withdrawal("m1")
        # 含重复传输与重复撤回。
        return [m1, m2, m3, m4, w1, m1, w1]

    def _summary(self, result: ReconcileResult):
        return (
            tuple(sorted(result.parents.items())),
            tuple(
                sorted(
                    (op, o.status, o.reason) for op, o in result.outcomes.items()
                )
            ),
            result.replay_order,
            tuple(sorted(result.withdrawals)),
        )

    def test_three_replicas_different_orders_converge(self):
        rng = random.Random(20261203)
        orders = []
        for _ in range(3):
            order = self._message_set()
            rng.shuffle(order)
            if order not in orders:
                orders.append(order)
        self.assertGreaterEqual(len(orders), 2, "合成数据应产生不同的收受顺序")

        summaries = []
        for order in orders:
            replica = Replica(base_tree())
            # 每一步快照都必须保持是一棵树。
            for message in order:
                replica.deliver(message)
                self.assertTrue(is_tree(replica.snapshot().parents))
            summaries.append(self._summary(replica.snapshot()))

        self.assertEqual(len({s[0] for s in summaries}), 1)  # 父级一致
        self.assertEqual(len({s[1] for s in summaries}), 1)  # 状态与原因一致
        self.assertEqual(len({s[2] for s in summaries}), 1)  # 重放顺序一致
        self.assertEqual(len({s[3] for s in summaries}), 1)  # 撤回集合一致

        parents_items, outcomes_items, replay_order, _ = summaries[0]
        self.assertEqual(replay_order, ("m4", "m2", "m3"))
        outcomes = {op: (status, reason) for op, status, reason in outcomes_items}
        self.assertEqual(outcomes["m1"][0], WITHDRAWN)
        self.assertEqual(
            [outcomes[op][0] for op in replay_order],
            [APPLIED, APPLIED, APPLIED],
        )
        # 最终形成一条链：r -> a -> d -> c -> b。
        self.assertEqual(
            dict(parents_items),
            {"r": None, "a": "r", "d": "a", "c": "d", "b": "c"},
        )

    def test_full_shuffle_matches_one_shot_reconcile(self):
        rng = random.Random(7)
        order = self._message_set()
        rng.shuffle(order)
        replica = Replica(base_tree())
        replica.deliver_batch(order)
        incremental = self._summary(replica.snapshot())
        one_shot = self._summary(reconcile(base_tree(), self._message_set()))
        self.assertEqual(incremental, one_shot)


class TreeInvariantFuzzTest(unittest.TestCase):
    def test_incremental_snapshots_always_form_a_tree(self):
        rng = random.Random(99)
        nodes = ["r", "a", "b", "c", "d"]
        messages = [
            Move("m1", "a", "b", 1),
            Move("m2", "b", "a", 2),       # 与 m1 互斥的环移动
            Move("m3", "c", "a", 3, deps=frozenset({"m1"})),
            Move("m4", "d", "c", 4),
            Move("m5", "a", "a", 5),       # 自环，必跳过
            Withdrawal("m1"),
            Move("m6", "c", "b", 6, deps=frozenset({"mX"})),  # 缺前驱
            Withdrawal("mX"),                                 # 撤回补缺
        ]
        rng.shuffle(messages)
        replica = Replica(base_tree())
        for message in messages:
            replica.deliver(message)
            result = replica.snapshot()
            self.assertTrue(is_tree(result.parents))
            self.assertEqual(set(result.parents), set(nodes))

        final = replica.snapshot()
        statuses = {op: o.status for op, o in final.outcomes.items()}
        self.assertEqual(statuses["m1"], WITHDRAWN)
        self.assertEqual(statuses["m5"], SKIPPED_CYCLE)
        self.assertIn(statuses["m2"], {APPLIED, SKIPPED_CYCLE})
        self.assertIn(statuses["m6"], {APPLIED, PENDING})


if __name__ == "__main__":
    unittest.main()
