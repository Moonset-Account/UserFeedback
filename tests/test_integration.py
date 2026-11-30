"""端到端集成测试：题面轨迹重放、多流交错、随机化不变量。"""

import random
import unittest

from forwarding_sim import (
    DrainReceipt,
    ForwardingScheduler,
    LinkSpec,
    Packet,
    POLICY_STAY,
    POLICY_WAIT,
    SelectorContext,
    flow_trajectory,
    receive_windows,
    validate_schedule,
)


def slow_then_fast(fast_id: str):
    def _selector(ctx: SelectorContext) -> str:
        if ctx.current_link is None:
            return ctx.candidates[0]
        return fast_id

    return _selector


class TitleScenarioTest(unittest.TestCase):
    """完整重放“慢链在途 -> 空闲快链”的轨迹，并交错第二条流。"""

    def setUp(self) -> None:
        self.links = [
            LinkSpec("A-slow", capacity_per_tick=2, min_delay=8, max_delay=12),
            LinkSpec("B-fast", capacity_per_tick=2, min_delay=1, max_delay=2),
        ]
        self.link_map = {l.link_id: l for l in self.links}

    def test_end_to_end_stay_wait_and_replay(self):
        # --- stay 策略：不安全就维持老路 ---
        stay = ForwardingScheduler(
            self.links, idle_threshold=3, selector=slow_then_fast("B-fast")
        )
        stay_result = stay.simulate(
            [
                Packet("f", 0, 0),   # A [8,12]
                Packet("g", 0, 1),   # A（首包选择器选 A）[9,13]
                Packet("f", 1, 5),   # 换 B 不安全 -> 留 A [13,17]
                Packet("g", 1, 2),   # 与 g0 空闲 1 <= 3 -> 留 A [10,14]
                Packet("f", 2, 10),  # 仍不安全（11 < 17）-> 留 A [18,22]
            ]
        )
        self.assertEqual(stay_result.blocked, [])
        self.assertEqual(
            [sp.link_id for sp in stay_result.flow_packets("f")],
            ["A-slow", "A-slow", "A-slow"],
        )
        self.assertEqual(
            validate_schedule(stay_result.scheduled, self.link_map), []
        )

        # --- wait 策略：同一份轨迹加排空回执，f 后续改走 B ---
        waiter = ForwardingScheduler(
            self.links, idle_threshold=3,
            switch_policy=POLICY_WAIT, selector=slow_then_fast("B-fast"),
        )
        receipts = [
            # tick9 回执：A 上 f 已排空到水位 1（覆盖 seq0、seq1）。
            DrainReceipt("f", "A-slow", watermark_seq=1, drain_tick=9),
        ]
        wait_result = waiter.simulate(
            [
                Packet("f", 0, 0),   # A [8,12]
                Packet("f", 1, 5),   # 挂起等回执
                Packet("f", 2, 10),  # 排在挂起队列后
                Packet("g", 0, 1),   # 不受影响，走 A [9,13]
            ],
            receipts,
        )
        self.assertEqual(wait_result.blocked, [])
        traj = flow_trajectory(wait_result.scheduled, self.link_map, "f")
        self.assertEqual([w.seq for w in traj], [0, 1, 2])
        self.assertEqual(
            [w.link_id for w in traj], ["A-slow", "B-fast", "B-fast"]
        )
        # 回执 tick9 后才发送：seq1 出发 9 -> [10,11]；seq2 顺延 10 -> [11,12]。
        self.assertEqual(
            (traj[1].departure_tick, traj[1].earliest_arrival,
             traj[1].latest_arrival),
            (9, 10, 11),
        )
        self.assertEqual(
            (traj[2].departure_tick, traj[2].earliest_arrival,
             traj[2].latest_arrival),
            (10, 11, 12),
        )
        self.assertEqual(
            validate_schedule(
                wait_result.scheduled, self.link_map, receipts
            ),
            [],
        )

    def test_each_flow_keeps_receive_order_across_switch(self):
        # 安全换链后，逐包接收区间仍按序号不重叠地向后推进。
        scheduler = ForwardingScheduler(
            self.links, idle_threshold=3, selector=slow_then_fast("B-fast")
        )
        result = scheduler.simulate(
            [
                Packet("f", 0, 0),   # A [8,12]
                Packet("f", 1, 5),   # 留 A [13,17]
                Packet("f", 2, 17),  # 安全换 B [18,19]
                Packet("f", 3, 18),  # 同拍相邻包，跟 B，出发 18 -> [19,20]
            ]
        )
        windows = flow_trajectory(result.scheduled, self.link_map, "f")
        for prev, nxt in zip(windows, windows[1:]):
            self.assertLessEqual(prev.latest_arrival, nxt.earliest_arrival)
        self.assertEqual(
            [w.link_id for w in windows],
            ["A-slow", "A-slow", "B-fast", "B-fast"],
        )


class MultiFlowInterleavingTest(unittest.TestCase):
    def test_capacity_shared_across_flows_and_per_flow_order_kept(self):
        links = [
            LinkSpec("A", capacity_per_tick=1, min_delay=2, max_delay=4),
            LinkSpec("B", capacity_per_tick=1, min_delay=1, max_delay=3),
        ]
        link_map = {l.link_id: l for l in links}
        scheduler = ForwardingScheduler(links, idle_threshold=2)

        packets = [
            Packet("f", 0, 0),
            Packet("g", 0, 0),
            Packet("h", 0, 0),
            Packet("f", 1, 1),
            Packet("g", 1, 1),
            Packet("h", 1, 4),
        ]
        result = scheduler.simulate(packets)
        self.assertEqual(result.blocked, [])
        self.assertEqual(validate_schedule(result.scheduled, link_map), [])

        # 每条流的出发拍与最早到达都按序号单调不减。
        for flow_id in ("f", "g", "h"):
            traj = flow_trajectory(result.scheduled, link_map, flow_id)
            self.assertEqual([w.seq for w in traj], [0, 1])
            self.assertLessEqual(
                traj[0].departure_tick, traj[1].departure_tick
            )
            self.assertLessEqual(
                traj[0].earliest_arrival, traj[1].earliest_arrival
            )

        # 每拍每链路总发送数（含初始排队 0）不超过容量 1。
        per_link_tick: dict[tuple[str, int], int] = {}
        for sp in result.scheduled:
            key = (sp.link_id, sp.departure_tick)
            per_link_tick[key] = per_link_tick.get(key, 0) + 1
        self.assertTrue(all(count <= 1 for count in per_link_tick.values()))


class RandomizedInvariantTest(unittest.TestCase):
    def test_random_stay_schedules_always_validate(self):
        rng = random.Random(20261201)
        for _ in range(25):
            links = [
                LinkSpec(
                    "A",
                    capacity_per_tick=rng.randint(1, 3),
                    min_delay=rng.randint(0, 3),
                    max_delay=rng.randint(3, 8),
                    initial_queue=rng.randint(0, 2),
                ),
                LinkSpec(
                    "B",
                    capacity_per_tick=rng.randint(1, 3),
                    min_delay=rng.randint(0, 2),
                    max_delay=rng.randint(1, 6),
                    initial_queue=rng.randint(0, 2),
                ),
            ]
            scheduler = ForwardingScheduler(
                links, idle_threshold=rng.randint(0, 5),
                switch_policy=POLICY_STAY,
            )
            packets = []
            for flow_id in ("f", "g", "h"):
                tick = rng.randint(0, 3)
                for seq in range(rng.randint(1, 6)):
                    packets.append(Packet(flow_id, seq, tick))
                    tick += rng.randint(0, 6)
            rng.shuffle(packets)

            result = scheduler.simulate(packets)
            self.assertEqual(result.blocked, [])
            self.assertEqual(
                validate_schedule(result.scheduled, links), []
            )

            # 重放区间与调度记录一致，且每条流按序号区间有序。
            windows = receive_windows(result.scheduled, links)
            by_flow: dict[str, list] = {}
            for w in windows:
                by_flow.setdefault(w.flow_id, []).append(w)
            for traj in by_flow.values():
                ordered = sorted(traj, key=lambda w: w.seq)
                for prev, nxt in zip(ordered, ordered[1:]):
                    self.assertLessEqual(
                        prev.earliest_arrival, nxt.earliest_arrival
                    )


if __name__ == "__main__":
    unittest.main()
