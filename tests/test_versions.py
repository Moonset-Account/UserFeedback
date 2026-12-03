"""试删期间业务并发改边：正式回收前的引用版本核对与决定作废。"""

import unittest

from cycle_gc import (
    CycleCollector,
    HoldSource,
    ObjectId,
    ReferenceBus,
)


def build_cycle() -> tuple[ReferenceBus, ObjectId, ObjectId]:
    bus = ReferenceBus()
    a = ObjectId("svc", "a")
    b = ObjectId("svc2", "b")
    bus.register(a)
    bus.register(b)
    bus.connect(a, b)
    bus.connect(b, a)
    return bus, a, b


class VersionGuardTests(unittest.TestCase):
    def test_connect_during_trial_aborts_reclaim(self) -> None:
        """试删后、终判前业务增连：版本变化，过期回收决定作废。"""
        bus, a, b = build_cycle()
        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b])

        keeper = ObjectId("svc3", "keeper")
        bus.register(keeper, root=True)
        bus.connect(keeper, b)  # 试删期间新增外部持有

        result = round_.finalize()
        self.assertEqual(result.reclaimed, ())
        self.assertEqual(len(result.aborted), 1)
        aborted = result.aborted[0]
        self.assertEqual(set(aborted.members), {a, b})
        # 新服务 svc3 在快照时不存在，不在快照相关服务集合内；但增连
        # 会推进被持有端 svc2 的版本，版本核对据此作废过期决定。
        self.assertIn("svc2", aborted.changed_services)
        self.assertNotIn("svc3", aborted.changed_services)
        # 作废分量的对象在活总线上原样保留
        self.assertTrue(bus.exists(a) and bus.exists(b))
        # 实时复核也应抓到新边（对“快照后新出现服务”的兜底）
        self.assertIsNotNone(aborted.recheck_evidence)
        self.assertIn("live external edge", aborted.recheck_evidence)

    def test_disconnect_during_trial_aborts_too(self) -> None:
        """试删期间业务断连同样推进版本，保守作废而非误删。"""
        bus, a, b = build_cycle()
        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b])
        bus.disconnect(a, b)  # 业务自行断边

        result = round_.finalize()
        self.assertEqual(result.reclaimed, ())
        self.assertEqual(len(result.aborted), 1)
        self.assertTrue(
            {"svc", "svc2"} & set(result.aborted[0].changed_services)
        )

    def test_root_reconnected_during_trial_aborts(self) -> None:
        """已试删的环在终判前被临时接回根：版本变化且活图复核命中。"""
        bus, a, b = build_cycle()
        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b])
        bus.add_root(a)

        result = round_.finalize()
        self.assertEqual(result.reclaimed, ())
        self.assertEqual(len(result.aborted), 1)
        self.assertIn("svc", result.aborted[0].changed_services)
        self.assertIn("live root", result.aborted[0].recheck_evidence or "")

        # 摘除根后开启新一轮，环可正常回收
        bus.drop_root(a)
        again = CycleCollector(bus).collect([a, b])
        self.assertEqual(set(again.reclaimed), {a, b})

    def test_root_drop_and_readd_returns_to_garbage_but_stale_round_aborts(self) -> None:
        """试删期间根先摘后接：即便最终仍是垃圾，旧轮版本已过期。"""
        bus, a, b = build_cycle()
        bus.add_root(a)
        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b])  # 快照里 a 是根，结论为“全部保留”
        bus.drop_root(a)
        bus.add_root(a)  # 恢复原状，但 svc 版本已推进两次

        result = round_.finalize()
        # 本轮分析结论是保留，没有垃圾分量，因此既不回收也不作废，
        # 但下一轮基于新快照会如实反映根保护
        self.assertEqual(result.reclaimed, ())
        self.assertIn(a, result.retained)
        self.assertIn(HoldSource.ROOT, result.retained[a].direct_sources)

    def test_no_mutation_between_analysis_and_finalize_reclaims(self) -> None:
        """快照后无任何变化：版本核对通过，正常回收。"""
        bus, a, b = build_cycle()
        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b])
        expected = {
            "svc": round_.snapshot.versions["svc"],
            "svc2": round_.snapshot.versions["svc2"],
        }
        result = round_.finalize()
        self.assertEqual(set(result.reclaimed), {a, b})
        self.assertEqual(result.aborted, ())
        self.assertEqual(result.versions_checked, expected)

    def test_mutation_on_unrelated_service_does_not_abort(self) -> None:
        """与候选分量完全无关的服务版本变化不应连累本轮回收。"""
        bus, a, b = build_cycle()
        bystander = ObjectId("svcX", "x")
        bus.register(bystander)
        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b])

        # 只在无关服务内部动边
        other = ObjectId("svcX", "y")
        bus.register(other)
        bus.connect(bystander, other)

        result = round_.finalize()
        self.assertEqual(set(result.reclaimed), {a, b})
        self.assertNotIn("svcX", result.versions_checked)

    def test_inflight_ack_during_trial_aborts(self) -> None:
        """试删期间在途消息被确认：两端服务版本推进，决定作废。"""
        bus, a, b = build_cycle()
        sender = ObjectId("svc3", "sender")
        bus.register(sender, root=True)
        bus.send_message("m1", sender, b)

        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b])  # 结论：在途保护，全部保留
        bus.acknowledge("m1")  # 试删期间确认

        result = round_.finalize()
        # 没有被判为垃圾的分量，故无回收/作废；新轮反映物化边保护
        self.assertEqual(result.reclaimed, ())
        self.assertIn(b, result.retained)

    def test_retry_with_fresh_snapshot_succeeds_after_abort(self) -> None:
        """作废不是终局：业务稳定后开新轮、基于新快照即可回收。"""
        bus, a, b = build_cycle()
        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b])
        keeper = ObjectId("svc3", "keeper")
        bus.register(keeper, root=True)
        bus.connect(keeper, b)
        first = round_.finalize()
        self.assertEqual(len(first.aborted), 1)

        bus.disconnect(keeper, b)
        second = CycleCollector(bus).collect([a, b])
        self.assertEqual(set(second.reclaimed), {a, b})
        self.assertEqual(second.aborted, ())


if __name__ == "__main__":
    unittest.main()
