"""与按 (逻辑时刻, 稳定身份) 排序的串行执行逐条比对。"""

import unittest

from optimistic.kernel import (
    Deliver,
    Message,
    OptimisticKernel,
    Send,
    Synchronize,
)
from optimistic.scenarios import (
    anti_first_scenario,
    cascade_scenario,
    chain_rule,
    committed_projection,
    initial_states,
    same_tick_scenario,
    serial_execute,
)


class TestSerialEquivalence(unittest.TestCase):
    def test_all_three_short_traces(self):
        for name, builder in [
            ("cascade", cascade_scenario),
            ("anti_first", anti_first_scenario),
            ("same_tick", same_tick_scenario),
        ]:
            with self.subTest(scenario=name):
                initial, rule, seeds, trace = builder()
                kernel = OptimisticKernel(initial, rule).run(trace)
                states, outputs = committed_projection(kernel)
                ref = serial_execute(initial, rule, seeds)
                self.assertEqual(states, ref.states)
                self.assertEqual(len(outputs), len(ref.outputs))
                for got, want in zip(outputs, ref.outputs):
                    self.assertEqual(got, want)

    def test_ordered_two_seed_chain(self):
        # 无回滚的正常场景：两条独立种子消息各自沿链传播
        n = 3
        initial = initial_states(n)
        rule = chain_rule(n)
        x = Message(mid="x", time=1, src=None, dst=0, content=2)
        y = Message(mid="y", time=2, src=None, dst=0, content=3)
        trace = [
            Send(x),
            Deliver("x", 0),
            Deliver("x.p1", 1),
            Deliver("x.p1.p2", 1),
            Send(y),
            Deliver("y", 0),
            Deliver("y.p1", 2),
            Deliver("y.p1.p2", 2),
            Synchronize({pid: 10**9 for pid in range(n)}),
        ]
        kernel = OptimisticKernel(initial, rule).run(trace)
        self.assertEqual(kernel.rollback_count(), 0)
        states, outputs = committed_projection(kernel)
        ref = serial_execute(initial, rule, [x, y])
        self.assertEqual(states, ref.states)
        self.assertEqual(outputs, ref.outputs)

    def test_outputs_sorted_by_time_then_identity(self):
        initial, rule, seeds, trace = same_tick_scenario()
        kernel = OptimisticKernel(initial, rule).run(trace)
        events = kernel.committed_events()
        keys = [(t, oid) for (t, oid, _c, _i) in events]
        self.assertEqual(keys, sorted(keys))

    def test_rerun_instances_are_distinguishable(self):
        # 同一稳定 oid 在回滚前后产生不同实例号；只有未撤销的实例被提交
        initial, rule, seeds, trace = cascade_scenario()
        kernel = OptimisticKernel(initial, rule).run(trace)
        # 审计日志里同一 oid 出现过多个处理尝试实例
        attempts = {}
        for ev in kernel.events("process"):
            for oid, inst in ev["outputs"]:
                attempts.setdefault(oid, set()).add(inst)
        multi = {oid: insts for oid, insts in attempts.items() if len(insts) > 1}
        self.assertTrue(multi, "重演后未观察到可区分的输出实例")
        # 已提交集合中每个 (oid, instance) 唯一
        committed_keys = [
            (o.oid, o.instance) for o in kernel.committed()
        ]
        self.assertEqual(len(committed_keys), len(set(committed_keys)))
        # 被撤销的暂定输出均未提交
        retracted = [
            (t.oid, t.instance)
            for part in kernel.partitions.values()
            for rec in part.history
            for t in rec.tentative_outputs
            if t.retracted
        ]
        for key in retracted:
            self.assertNotIn(key, committed_keys)

    def test_serial_executor_is_deterministic(self):
        initial, rule, seeds, _ = cascade_scenario()
        r1 = serial_execute(initial, rule, seeds)
        r2 = serial_execute(initial, rule, list(reversed(seeds)))
        # 种子传入顺序不影响串行结果（内部按 (time, mid) 排序）
        self.assertEqual(r1.states, r2.states)
        self.assertEqual(r1.outputs, r2.outputs)


if __name__ == "__main__":
    unittest.main()
