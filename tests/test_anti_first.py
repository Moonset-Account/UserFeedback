"""撤销先到（anti-message arrives first）场景测试。"""

import unittest

from optimistic.kernel import (
    Deliver,
    Effect,
    KernelError,
    Message,
    OptimisticKernel,
    Send,
)
from optimistic.scenarios import (
    anti_first_scenario,
    assert_matches_serial,
)


class TestAntiFirst(unittest.TestCase):
    def setUp(self):
        self.initial, self.rule, self.seeds, self.trace = anti_first_scenario()
        self.kernel = OptimisticKernel(self.initial, self.rule).run(self.trace)

    def test_anti_buffered_then_annihilated(self):
        buffered = self.kernel.events("anti_buffered")
        self.assertEqual(len(buffered), 1)
        self.assertEqual(buffered[0]["mid"], "a.p1")
        self.assertEqual(buffered[0]["instance"], 1)
        annihilated = self.kernel.events("annihilate")
        self.assertEqual(len(annihilated), 1)
        self.assertEqual(
            (annihilated[0]["mid"], annihilated[0]["instance"]),
            ("a.p1", 1),
        )
        # 被湮灭的原消息从未进入处理历史
        p1_processed = [
            e for e in self.kernel.events("process") if e["partition"] == 1
        ]
        self.assertEqual(
            [(e["mid"], e["instance"]) for e in p1_processed],
            [("s.p1", 2), ("a.p1", 3)],
        )

    def test_buffered_anti_does_not_mismatch_new_instance(self):
        # 重演产生的 a.p1#3 是不同实例，正常处理；缓存反消息只认 #1
        p1 = self.kernel.partitions[1]
        self.assertEqual(p1.pending_anti, {})  # 配对后缓存清空
        self.assertIn(("a.p1", 3), p1.seen_positive)
        self.assertNotIn(("a.p1", 1), p1.seen_positive)

    def test_no_rollback_on_receiver_partition(self):
        # p1 没有历史回滚（回滚只发生在 p0）
        p1_rollbacks = [
            e for e in self.kernel.events("rollback") if e["partition"] == 1
        ]
        self.assertEqual(p1_rollbacks, [])
        self.assertEqual(self.kernel.rollback_count(), 1)

    def test_matches_serial_execution_item_by_item(self):
        assert_matches_serial(
            self, self.kernel, self.initial, self.rule, self.seeds
        )

    def test_buffered_anti_annihilates_and_never_processes(self):
        # 独立小轨迹：反消息先缓存，原消息后到即湮灭，不进队列、不进历史
        from optimistic.kernel import Effect

        def rule(state, msg):
            return Effect(state=state)

        k = OptimisticKernel({0: {"n": 0}, 1: {"n": 0}}, rule)
        m = Message(mid="x", time=3, src=0, dst=1, content=1, instance=0)
        anti = m.anti()
        k._in_transit[m.transit_key()] = m          # noqa: SLF001
        k._in_transit[anti.transit_key()] = anti    # noqa: SLF001
        k.step(Deliver("x", 0, is_anti=True))
        self.assertEqual(k.pending_anti(1), [("x", 0)])
        # 原消息后到：配对湮灭，不报错、不入队、不留处理记录
        k.step(Deliver("x", 0, is_anti=False))
        self.assertEqual(k.pending_anti(1), [])
        self.assertEqual(k.partitions[1].queue, [])
        self.assertEqual(k.partitions[1].history, [])
        self.assertEqual(k.events("process"), [])

    def test_duplicate_positive_rejected(self):
        # 同身份正消息重复投递必须报错（在途表身份唯一）
        k = OptimisticKernel({0: {"n": 0}}, lambda s, m: Effect(state=s))
        m = Message(mid="x", time=3, src=None, dst=0, content=1, instance=0)
        k.step(Send(m))
        k.step(Deliver("x", 0, is_anti=False))
        k._in_transit[m.transit_key()] = m          # noqa: SLF001
        with self.assertRaises(KernelError):
            k.step(Deliver("x", 0, is_anti=False))

    def test_anti_for_processed_message_rolls_back(self):
        # 对照组：原消息已处理后反消息才到，应触发回滚而非缓存
        initial, rule, seeds, trace = anti_first_scenario()
        k = OptimisticKernel(initial, rule)
        k.step(trace[0])  # Send a
        k.step(trace[1])  # Deliver a -> p0 派生 a.p1#1
        k.step(Deliver("a.p1", 1))  # p1 处理原消息
        self.assertEqual(len(k.partitions[1].history), 1)
        # 反消息已随投递离开在途表，手工补一条同身份反消息模拟后到
        anti = Message(
            mid="a.p1", time=6, src=0, dst=1, content=9,
            instance=1, is_anti=True,
        )
        k._in_transit[anti.transit_key()] = anti    # noqa: SLF001
        k.step(Deliver("a.p1", 1, is_anti=True))
        self.assertEqual(
            [e["event"] for e in k.journal[-2:]],
            ["rollback", "annihilate"],
        )
        self.assertEqual(k.partitions[1].history, [])


if __name__ == "__main__":
    unittest.main()
