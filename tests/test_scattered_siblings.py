"""题面专项：容量（线程数）够，但完整兄弟核对凑不齐的节点。

构造思路：整核绑定模型下，容器只能按核搬迁。当一个被驱逐容器的所有
合规目的核都被**不可抢占**的运行容器整核占用时，虽然节点上空闲/可用
硬件线程的总数并不少，却没有任何一个完整兄弟核对可以交给它。
"""

import unittest

import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests 目录
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 工作区根

from numa_relayout.model import Container, UnplaceableReason
from numa_relayout.verifier import verify_plan
from tests.helpers import assert_clean, make_config


class ScatteredSiblingsTests(unittest.TestCase):
    def test_thread_capacity_sufficient_but_no_free_pair(self) -> None:
        from numa_relayout import relayout

        # 3 核 6 线程：
        #   核0 隔离，c1(uA) 待搬；
        #   核1 公共，被 max_pause=0 的 c2 整核占（两个线程都不可释放）；
        #   核2 uB 预留，c3 整核占（uA 容器跨单元不可用）。
        # 对 c1 而言：合规核只有核1，而核1 的兄弟线程整体被冻结占用，
        # 凑不出完整兄弟对 -> unplaceable(NO_FULL_SIBLING_PAIR)。
        config = make_config(
            core_reservations={0: None, 1: None, 2: "uB"},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=9),
                Container("c2", "uA", 1, max_pause_steps=0),
                Container("c3", "uB", 2, max_pause_steps=9),
            ],
            isolated=[0],
        )
        # 容量视角：6 个硬件线程、3 个容器，线程总数并不短缺。
        total_threads = sum(len(c.threads) for c in config.cores)
        self.assertGreaterEqual(total_threads, 2 * len(config.containers))

        plan = relayout(config)
        self.assertEqual({u.container_id for u in plan.unplaceable}, {"c1"})
        self.assertEqual(
            plan.unplaceable[0].reason,
            UnplaceableReason.NO_FULL_SIBLING_PAIR,
        )
        # 没有任何步骤产生，冻结容器原位保留。
        self.assertEqual(plan.steps, ())
        self.assertEqual(plan.final_bindings["c2"], 1)
        self.assertEqual(plan.final_bindings["c3"], 2)
        # 校验器认可该结论（未安置者留在隔离核，且已显式宣告）。
        self.assertEqual(verify_plan(config, plan), ())

    def test_pair_becomes_available_after_chain_eviction(self) -> None:
        """对照用例：同样紧凑的节点，只要占用者可暂停，链上就能腾出整核。"""
        from numa_relayout import relayout

        # 与上例同构，但 c2 允许暂停，且存在空闲核 3 承接抢占链。
        config = make_config(
            core_reservations={0: None, 1: None, 2: "uB", 3: None},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=9),
                Container("c2", "uA", 1, max_pause_steps=9),
                Container("c3", "uB", 2, max_pause_steps=9),
            ],
            isolated=[0],
        )
        plan = relayout(config)
        assert_clean(self, config, plan)
        self.assertEqual(plan.unplaceable, ())
        # c2 先让出核 1 给 c1，自己搬到公共空闲核 3。
        self.assertEqual(plan.final_bindings["c2"], 3)
        self.assertEqual(plan.final_bindings["c1"], 1)
        self.assertEqual(plan.final_bindings["c3"], 2)

    def test_reservation_fragments_pairs_across_units(self) -> None:
        """跨单元预留把完整核切碎：uA 视角下没有任何可整核使用的目的核。"""
        from numa_relayout import relayout

        # 4 核：核0 隔离（uA 的 c1），核1/核2 均预留给 uB，核3 预留给 uC。
        # 空闲线程名义上有 6 个，但没有一个核归属 uA 或公共池。
        config = make_config(
            core_reservations={0: None, 1: "uB", 2: "uB", 3: "uC"},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=9),
            ],
            isolated=[0],
        )
        free_threads = 2 * 3  # 核1..3 全空
        self.assertGreaterEqual(free_threads, 2)
        plan = relayout(config)
        self.assertEqual(len(plan.unplaceable), 1)
        self.assertEqual(
            plan.unplaceable[0].reason,
            UnplaceableReason.NO_COMPLIANT_CORE,
        )

    def test_all_pairs_occupied_by_immovable_containers(self) -> None:
        """多个被驱逐容器争抢，所有合规整核都被冻结容器占住。"""
        from numa_relayout import relayout

        # 核0、核1 隔离（c1、c2 待搬）；核2、核3 公共但分别被
        # max_pause=0 的 c3、c4 整核占；无空闲核。
        config = make_config(
            core_reservations={i: None for i in range(4)},
            containers=[
                Container("c1", "uA", 0, max_pause_steps=9),
                Container("c2", "uA", 1, max_pause_steps=9),
                Container("c3", "uA", 2, max_pause_steps=0),
                Container("c4", "uA", 3, max_pause_steps=0),
            ],
            isolated=[0, 1],
        )
        plan = relayout(config)
        unplaceable_ids = {u.container_id for u in plan.unplaceable}
        self.assertEqual(unplaceable_ids, {"c1", "c2"})
        for u in plan.unplaceable:
            self.assertEqual(u.reason, UnplaceableReason.NO_FULL_SIBLING_PAIR)
        self.assertEqual(verify_plan(config, plan), ())


if __name__ == "__main__":
    unittest.main()
