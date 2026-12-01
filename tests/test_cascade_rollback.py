"""三级连锁回滚场景测试。"""

import unittest

from optimistic.kernel import (
    Deliver,
    KernelError,
    Message,
    OptimisticKernel,
    Send,
)
from optimistic.scenarios import (
    assert_matches_serial,
    cascade_scenario,
    committed_projection,
)


class TestCascadeRollback(unittest.TestCase):
    def setUp(self):
        self.initial, self.rule, self.seeds, self.trace = cascade_scenario()
        self.kernel = OptimisticKernel(self.initial, self.rule).run(self.trace)

    def test_seven_rollbacks_three_level_chain(self):
        # 4 次 straggler 链回滚（p0..p3）+ 3 级反消息连锁（p1..p3）
        self.assertEqual(self.kernel.rollback_count(), 7)
        rollbacks = self.kernel.events("rollback")
        anti_chain = [r for r in rollbacks if r["annihilate"]]
        self.assertEqual(len(anti_chain), 3)
        self.assertEqual([r["partition"] for r in anti_chain], [1, 2, 3])
        # 每级连锁都发出了指向下游的反消息
        emitted = {r["partition"]: r["anti_emitted"] for r in anti_chain}
        self.assertEqual(emitted[1], [("a.p1.p2", 3)])
        self.assertEqual(emitted[2], [("a.p1.p2.p3", 3)])
        self.assertEqual(emitted[3], [])

    def test_state_restored_and_reprocessed(self):
        states, _ = committed_projection(self.kernel)
        # straggler s=100 先入账；a=10 链逐跳把累加值带向下游，
        # 各分区最终 acc 与串行 (time, mid) 全序执行完全一致
        self.assertEqual(states[0]["acc"], 110)
        self.assertEqual(states[1]["acc"], 210)
        self.assertEqual(states[2]["acc"], 310)
        self.assertEqual(states[3]["acc"], 410)
        # p0 的历史顺序严格符合 (time, mid) 全序
        self.assertEqual(
            states[0]["log"], [(0, "s", 100), (1, "a", 10)]
        )

    def test_anti_messages_annihilated_with_originals(self):
        annihilates = self.kernel.events("annihilate")
        mids = sorted((e["mid"], e["instance"]) for e in annihilates)
        self.assertIn(("a.p1", 1), mids)
        self.assertIn(("a.p1.p2", 1), mids)
        self.assertIn(("a.p1.p2.p3", 1), mids)
        # 结束时在途与各分区队列全部清空
        self.assertEqual(self.kernel.in_transit(), [])
        for pid, part in self.kernel.partitions.items():
            self.assertEqual(part.queue, [], f"p{pid} 队列未排空")

    def test_rerun_content_differs_but_identity_stable(self):
        # 旧实例在审计日志中留下处理记录，随后被反消息湮灭；
        # 重演产生同一稳定 mid 的派生事件，处理尝试号严格区分新旧实例，
        # 且重演后的内容与旧实例不同。
        processed = self.kernel.events("process")
        target = [
            e for e in processed
            if e["partition"] == 3 and e["mid"] == "a.p1.p2.p3"
        ]
        self.assertGreaterEqual(len(target), 2)  # 旧实例 + 至少一代重演
        # 稳定身份不变
        self.assertEqual({e["mid"] for e in target}, {"a.p1.p2.p3"})
        # 每次处理的尝试号（输出实例号）严格递增、互不相同
        attempts = [e["attempt"] for e in target]
        self.assertEqual(attempts, sorted(set(attempts)))
        # 旧消息实例 #1 确实执行过，且最终不在任何存活历史/队列中
        self.assertIn(1, [e["instance"] for e in target])
        for part in self.kernel.partitions.values():
            queued = [m.identity() for *_x, m in part.queue]
            history = [r.message.identity() for r in part.history]
            self.assertNotIn(("a.p1.p2.p3", 1), queued + history)
        # 重演后内容不同：p3 最终 acc=410（旧乐观链路本应停留在 10）
        self.assertEqual(self.kernel.state(3)["acc"], 410)

    def test_matches_serial_execution_item_by_item(self):
        assert_matches_serial(
            self, self.kernel, self.initial, self.rule, self.seeds
        )

    def test_committed_once_and_ordered(self):
        events = self.kernel.committed_events()
        oids = [(o[1], o[3]) for o in events]
        self.assertEqual(len(oids), len(set(oids)), "存在重复提交的输出实例")
        # 提交顺序按 (time, oid, instance)
        self.assertEqual(events, sorted(events, key=lambda e: (e[0], e[1], e[3])))

    def test_rollback_never_touches_committed_output(self):
        # 自定义规则：输出效果时刻 t0 早于事件时刻 t5，
        # GVT=5 的截面会提交输出却保留事件记录（化石回收要求事件时刻也 < GVT），
        # 随后迟到事件回滚该记录时必须因“撤销已提交输出”而报错。
        from optimistic.kernel import Derived, Effect, OutputTemplate

        def rule(state, msg):
            return Effect(
                state={"n": state["n"] + 1},
                derived=(Derived(mid="b", time=msg.time + 1, dst=1),),
                outputs=(OutputTemplate(oid=f"out-{msg.mid}", time=0),),
            )

        k = OptimisticKernel({0: {"n": 0}, 1: {"n": 0}}, rule)
        m = Message(mid="m", time=5, src=None, dst=0, content=1)
        k.step(Send(m))
        k.step(Deliver("m", 0))
        # 在途 b(t6) 与 p0 的 LVT=5 决定 GVT=5；t0 输出严格早于 GVT，被提交
        gvt = k.synchronize()
        self.assertEqual(gvt, 5)
        self.assertEqual(len(k.committed()), 1)
        # 事件记录仍在（事件时刻 5 不满足严格小于 GVT）
        self.assertEqual(len(k.partitions[0].history), 1)
        # 更早的 straggler 试图回滚已提交输出所属的历史段
        s = Message(mid="s", time=1, src=None, dst=0, content=2)
        k.step(Send(s))
        with self.assertRaises(KernelError):
            k.step(Deliver("s", 0))


if __name__ == "__main__":
    unittest.main()
