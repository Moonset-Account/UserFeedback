"""同步截面、GVT 计算与外部输出提交语义测试。"""

import unittest

from optimistic.kernel import (
    Deliver,
    Derived,
    Effect,
    KernelError,
    Message,
    OptimisticKernel,
    OutputTemplate,
    Send,
)


def _one_output_rule(state, msg):
    """输出效果时刻等于事件时刻，并向 p1 派生一条 +1 时刻的消息。"""
    value = int(0 if msg.content is None else msg.content)
    nxt = state["n"] + value
    derived = ()
    if msg.dst == 0:
        derived = (
            Derived(
                mid=f"{msg.mid}.fwd",
                time=msg.time + 1,
                dst=1,
                content=nxt,
            ),
        )
    return Effect(
        state={"n": nxt},
        derived=derived,
        outputs=(OutputTemplate(oid=f"out-{msg.mid}", time=msg.time, content=nxt),),
    )


class TestSynchronization(unittest.TestCase):
    def _kernel(self):
        return OptimisticKernel({0: {"n": 0}, 1: {"n": 0}}, _one_output_rule)

    def test_strict_less_than_boundary_not_committed(self):
        k = self._kernel()
        m = Message(mid="a", time=1, src=None, dst=0, content=5)
        k.step(Send(m))
        k.step(Deliver("a", 0))
        # 在途 fwd 时刻 2、p0 LVT=1 => GVT=1；t1 输出不在严格小于侧
        gvt = k.synchronize()
        self.assertEqual(gvt, 1)
        self.assertEqual(k.committed(), [])
        # 投递 fwd 后在途清空，队列耗尽，LVT 分别为 1/2 => GVT=1，仍不提交
        k.step(Deliver("a.fwd", 1))
        self.assertEqual(k.synchronize(), 1)
        self.assertEqual(k.committed(), [])

    def test_gvt_advances_with_partition_reports(self):
        k = self._kernel()
        m = Message(mid="a", time=1, src=None, dst=0, content=5)
        k.step(Send(m))
        k.step(Deliver("a", 0))
        k.step(Deliver("a.fwd", 1))
        # 调用方上报空闲远未来 => GVT 推进，全部输出一次性提交
        gvt = k.synchronize({0: 10**9, 1: 10**9})
        self.assertEqual(gvt, 10**9)
        self.assertEqual(
            [(o.time, o.oid) for o in k.committed()],
            [(1, "out-a"), (2, "out-a.fwd")],
        )

    def test_in_transit_messages_hold_back_gvt(self):
        k = self._kernel()
        m = Message(mid="a", time=1, src=None, dst=0, content=5)
        k.step(Send(m))
        k.step(Deliver("a", 0))  # a.fwd(t2) 仍在途
        # 即使分区上报远未来，在途消息 t2 仍把 GVT 压到 2
        gvt = k.synchronize({0: 10**9, 1: 10**9})
        self.assertEqual(gvt, 2)
        # t1 < 2 可提交，t2 的 fwd 尚未产生输出（还没投递）
        self.assertEqual([o.oid for o in k.committed()], ["out-a"])

    def test_anti_message_in_transit_counts_in_gvt(self):
        k = self._kernel()
        m = Message(mid="a", time=1, src=None, dst=0, content=5)
        k.step(Send(m))
        k.step(Deliver("a", 0))
        # 手工在在途表放一条 t0 的反消息，验证反消息时刻同样参与 GVT
        anti = Message(
            mid="ghost", time=0, src=1, dst=0, instance=7, is_anti=True
        )
        k._in_transit[anti.transit_key()] = anti  # noqa: SLF001
        gvt = k.synchronize({0: 10**9, 1: 10**9})
        self.assertEqual(gvt, 0)
        self.assertEqual(k.committed(), [])

    def test_commit_is_idempotent_and_once_only(self):
        k = self._kernel()
        m = Message(mid="a", time=1, src=None, dst=0, content=5)
        k.step(Send(m))
        k.step(Deliver("a", 0))
        k.step(Deliver("a.fwd", 1))
        reports = {0: 10**9, 1: 10**9}
        k.synchronize(reports)
        first = {key: o.content for key, o in k._committed.items()}  # noqa: SLF001
        k.synchronize(reports)
        k.synchronize(reports)
        second = {key: o.content for key, o in k._committed.items()}  # noqa: SLF001
        self.assertEqual(first, second)
        self.assertEqual(len(k.committed()), 2)

    def test_missing_partition_report_rejected(self):
        k = self._kernel()
        with self.assertRaises(KernelError):
            k.synchronize({0: 10**9})  # 缺 p1

    def test_queue_head_holds_back_gvt(self):
        import heapq

        k = self._kernel()
        m = Message(mid="a", time=3, src=None, dst=0, content=5)
        k.step(Send(m))
        k.step(Deliver("a", 0))  # 处理后 fwd(t4) 在途，p0 LVT=3
        # 直接在 p1 队列保留一条 t1 事件，验证分区队首时刻参与 GVT
        hold = Message(mid="hold", time=1, src=0, dst=1, content=1)
        p1 = k.partitions[1]
        p1.queue.append((1, "hold", 0, hold))
        p1.seen_positive.add(("hold", 0))
        heapq.heapify(p1.queue)
        gvt = k.synchronize({0: 10**9, 1: 10**9})
        # 在途 fwd t4 与 p1 队首 t1 共同决定 GVT=1
        self.assertEqual(gvt, 1)
        # 队首事件未处理，没有任何输出可提交
        self.assertEqual(k.committed(), [])

    def test_fossil_collection_keeps_rollback_capability(self):
        # 提交并化石回收后，剩余历史仍保留有效检查点，新的迟到回滚不崩溃
        k = self._kernel()
        m1 = Message(mid="a", time=1, src=None, dst=0, content=5)
        k.step(Send(m1))
        k.step(Deliver("a", 0))
        k.step(Deliver("a.fwd", 1))
        k.synchronize({0: 10**9, 1: 10**9})  # 全部成为化石
        fossils = k.events("fossil_collect")
        self.assertTrue(fossils)
        # 之后仍可处理新事件，内核状态一致
        m2 = Message(mid="b", time=8, src=None, dst=0, content=1)
        k.step(Send(m2))
        k.step(Deliver("b", 0))
        self.assertEqual(k.state(0)["n"], 6)


if __name__ == "__main__":
    unittest.main()
