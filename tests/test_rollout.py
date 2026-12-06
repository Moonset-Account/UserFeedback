"""发布规划器的本地离线功能测试（全部使用合成输入）。

覆盖：
  * 正常滚动迁移与最小完成时间
  * 边界：preheat/switch=0、单节点双能力、单副本、槽位全程占用
  * 交错：多副本不同耗时、最低可服务数约束下的排程
  * 无解：新版总槽位不足、无预热空间、可服务性无法维持
  * 不变量：RW 独占、槽位上限、预热槽等待期不释放、终态全部 SERVE
  * 独立重放 simulate 与 validate_plan 交叉校验
  * 输入校验与结果确定性
"""

import os
import sys
import unittest

# 允许 `python3 -m unittest discover -s tests` 直接导入工作区包
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rollout_planner import (
    MountMode,
    VolumeState,
    plan_rollout,
    simulate,
    validate_plan,
)

from factories import (
    basic_two_nodes,
    zero_cost_volumes,
    slot_hold_during_wait,
    insufficient_new_capacity,
    no_room_for_first_preheat,
    min_servable_blocks_cutover,
    dual_capable_single_node,
    three_replica_interleaving,
    single_replica_full_outage,
    mounts_of,
    rw_owner,
)


class TestBasicRollout(unittest.TestCase):
    def test_makespan_and_invariants(self):
        nodes, volumes = basic_two_nodes()
        res = plan_rollout(nodes, volumes, min_servable=1)

        self.assertTrue(res["feasible"])
        # 口径：每拍入口先倒计时再动作。每卷最短 p+w=2 拍；两卷可并行
        # 预热，但切换受 min_servable=1 约束必须串行 => 最优 4 拍
        self.assertEqual(res["makespan"], 4)
        self.assertEqual(len(res["timeline"]), 5)  # tick 0..4

        violations = validate_plan(
            nodes, volumes, 1, res["timeline"]
        )
        self.assertEqual(violations, [])

    def test_rw_exclusivity_every_tick(self):
        nodes, volumes = basic_two_nodes()
        res = plan_rollout(nodes, volumes, 1)
        for snap in res["timeline"]:
            rw = [m for m in snap["mounts"] if m["mode"] == MountMode.RW]
            vols = [m["volume"] for m in rw]
            self.assertEqual(len(vols), len(set(vols)))

    def test_slot_capacity_every_tick(self):
        nodes, volumes = basic_two_nodes()
        res = plan_rollout(nodes, volumes, 1)
        for snap in res["timeline"]:
            for nid, info in snap["node_slots"].items():
                self.assertLessEqual(info["used"], info["slots"])

    def test_final_state_all_serve_rw_on_new_node(self):
        nodes, volumes = basic_two_nodes()
        res = plan_rollout(nodes, volumes, 1)
        last = res["timeline"][-1]
        self.assertEqual(last["tick"], res["makespan"])
        self.assertEqual(len(last["mounts"]), 2)
        for m in last["mounts"]:
            self.assertEqual(m["mode"], MountMode.RW)
            self.assertEqual(m["state"], VolumeState.SERVE)
            self.assertEqual(m["node"], "new1")
        self.assertEqual(sorted(last["servable"]), ["v1", "v2"])

    def test_servable_never_below_minimum(self):
        nodes, volumes = basic_two_nodes()
        res = plan_rollout(nodes, volumes, 1)
        for snap in res["timeline"]:
            self.assertGreaterEqual(len(snap["servable"]), 1)

    def test_deterministic(self):
        nodes, volumes = basic_two_nodes()
        r1 = plan_rollout(nodes, volumes, 1)
        r2 = plan_rollout(nodes, volumes, 1)
        self.assertEqual(r1["actions"], r2["actions"])
        self.assertEqual(r1["makespan"], r2["makespan"])


class TestStateMachineSemantics(unittest.TestCase):
    def test_warm_keeps_legacy_servable(self):
        """预热期间旧 RW 仍在，卷保持可服务且同时存在 RO 挂载。"""
        nodes = [
            {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
            {"id": "new1", "slots": 2, "runs_old": False, "runs_new": True},
        ]
        volumes = [
            {"id": "v1", "old_node": "old1", "preheat": 2, "switch": 1},
            {"id": "v2", "old_node": "old1", "preheat": 2, "switch": 1},
        ]
        res = plan_rollout(nodes, volumes, 1)
        self.assertTrue(res["feasible"])
        # p=2：启动拍倒计时后 remaining=1，下一快照仍为 WARM
        warm_ticks = [
            s for s in res["timeline"]
            if any(m["state"] == VolumeState.WARM for m in s["mounts"])
        ]
        self.assertTrue(warm_ticks)
        for snap in warm_ticks:
            for m in snap["mounts"]:
                if m["state"] == VolumeState.WARM:
                    vid = m["volume"]
                    self.assertEqual(m["mode"], MountMode.RO)
                    self.assertEqual(m["node"], "new1")
                    # 同一卷旧节点仍有 RW
                    self.assertEqual(rw_owner(snap, vid), "old1")
                    self.assertIn(vid, snap["servable"])

    def test_switch_phase_not_servable(self):
        nodes, volumes = basic_two_nodes()
        res = plan_rollout(nodes, volumes, 1)
        for snap in res["timeline"]:
            switching = [
                m["volume"] for m in snap["mounts"]
                if m["state"] == VolumeState.SWITCH
            ]
            for vid in switching:
                self.assertNotIn(vid, snap["servable"])
                modes = {m["mode"] for m in mounts_of(snap, vid)}
                self.assertEqual(modes, {MountMode.SWITCHING})

    def test_preheat_slot_held_through_wait(self):
        """两台新节点各 1 槽：预热/等待期间槽位不释放，两卷被钉在
        不同节点上，且切换完成前无法再容纳任何预热。"""
        nodes, volumes = slot_hold_during_wait()
        res = plan_rollout(nodes, volumes, 1)
        self.assertTrue(res["feasible"])
        for snap in res["timeline"]:
            for nid in ("new1", "new2"):
                self.assertLessEqual(
                    snap["node_slots"][nid]["used"], 1
                )

        # 两卷的新副本必须落在不同节点（各自独占 1 槽）
        last = res["timeline"][-1]
        owners = {
            m["volume"]: m["node"]
            for m in last["mounts"] if m["state"] == VolumeState.SERVE
        }
        self.assertEqual(len(set(owners.values())), 2)

        # 两卷在不同节点并行预热（p=2 占 2 拍），切换串行（w=1 各 1 拍）
        # => 最优 5 拍
        self.assertEqual(res["makespan"], 5)

        # 在任何卷进入 SERVE 之前，两个新节点的槽都被预热/等待占用，
        # 不可能出现第三个 RO 挂载
        for snap in res["timeline"]:
            serve_count = sum(
                1 for m in snap["mounts"]
                if m["state"] == VolumeState.SERVE
            )
            ro_count = sum(
                1 for m in snap["mounts"] if m["mode"] == MountMode.RO
            )
            if serve_count == 0:
                self.assertLessEqual(ro_count, 2)


class TestZeroCostBoundaries(unittest.TestCase):
    def test_zero_preheat_and_switch_same_tick(self):
        nodes, volumes = zero_cost_volumes()
        res = plan_rollout(nodes, volumes, 1)
        self.assertTrue(res["feasible"])
        # p=0/w=0：两卷都可在同一拍启动并即时切换，当拍即 SERVE，
        # 且全程可服务数不降 => 1 拍完成
        self.assertEqual(res["makespan"], 1)
        self.assertEqual(
            validate_plan(nodes, volumes, 1, res["timeline"]), []
        )
        self.assertTrue(res["actions"][0]["cuts"])

    def test_instant_cutover_releases_old_slot_same_tick(self):
        """p=0/w=0 同拍启动+切换时，旧槽与新槽在同一拍内交接，
        且零耗时切换当拍即进入新版 RW 服务。"""
        nodes, volumes = zero_cost_volumes()
        res = plan_rollout(nodes, volumes, 1)
        first = res["timeline"][1]
        for cut_vid in first["action"]["cuts"]:
            self.assertEqual(rw_owner(first, cut_vid), "new1")
            self.assertIn(cut_vid, first["servable"])
        # 两卷同拍迁移：旧节点槽位全部释放，新节点接管两个 RW 槽
        self.assertEqual(first["node_slots"]["old1"]["used"], 0)
        self.assertEqual(first["node_slots"]["new1"]["used"], 2)
        self.assertEqual(len(first["action"]["cuts"]), 2)

    def test_zero_switch_means_one_tick_outage_only(self):
        """switch=0 时切换拍结束即 SERVE，SWITCH 状态不在快照中停留。"""
        nodes = [
            {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
            {"id": "new1", "slots": 2, "runs_old": False, "runs_new": True},
        ]
        volumes = [
            {"id": "v1", "old_node": "old1", "preheat": 2, "switch": 0},
            {"id": "v2", "old_node": "old1", "preheat": 2, "switch": 0},
        ]
        res = plan_rollout(nodes, volumes, 1)
        self.assertTrue(res["feasible"])
        # 切换动作拍结束后立即 SERVE，时间线中不残留 SWITCH 快照
        for snap in res["timeline"]:
            self.assertFalse(any(
                m["state"] == VolumeState.SWITCH for m in snap["mounts"]
            ))
        last = res["timeline"][-1]
        self.assertEqual(rw_owner(last, "v1"), "new1")
        self.assertEqual(rw_owner(last, "v2"), "new1")


class TestDualCapableNode(unittest.TestCase):
    def test_same_node_migration_slot_borrow_and_return(self):
        nodes, volumes = dual_capable_single_node()
        res = plan_rollout(nodes, volumes, 1)
        self.assertTrue(res["feasible"])
        for snap in res["timeline"]:
            self.assertLessEqual(snap["node_slots"]["n1"]["used"], 3)
        self.assertEqual(
            validate_plan(nodes, volumes, 1, res["timeline"]), []
        )
        last = res["timeline"][-1]
        for m in last["mounts"]:
            self.assertEqual(m["node"], "n1")
            self.assertEqual(m["state"], VolumeState.SERVE)

    def test_single_slot_dual_node_no_room_to_preheat(self):
        """单槽单卷、p>0：借不出第二个槽，动态搜索报 slots 约束。"""
        nodes, volumes = no_room_for_first_preheat()
        res = plan_rollout(nodes, volumes, 1)
        self.assertFalse(res["feasible"])
        diag = res["diagnosis"]
        self.assertEqual(diag["kind"], "slots")
        self.assertEqual(diag["node_id"], "n1")
        self.assertEqual(diag["action"]["volume"], "v1")


class TestInterleaving(unittest.TestCase):
    def test_three_replicas_respect_min_servable(self):
        nodes, volumes = three_replica_interleaving()
        res = plan_rollout(nodes, volumes, min_servable=2)
        self.assertTrue(res["feasible"])
        self.assertEqual(
            validate_plan(nodes, volumes, 2, res["timeline"]), []
        )
        for snap in res["timeline"]:
            self.assertGreaterEqual(len(snap["servable"]), 2)
        # 任一拍 SWITCH 中的卷至多 1 个（否则可服务数掉到 1）
        for snap in res["timeline"]:
            switching = [
                m for m in snap["mounts"]
                if m["state"] == VolumeState.SWITCH
            ]
            self.assertLessEqual(len(switching), 1)

    def test_min_servable_two_never_served_below(self):
        """预热本身不降低可服务数：在没有任何切换进行的快照中，
        旧副本始终在，可服务数保持为全部 3 个。"""
        nodes, volumes = three_replica_interleaving()
        res = plan_rollout(nodes, volumes, 2)
        warm_only_snaps = [
            s for s in res["timeline"]
            if any(m["state"] == VolumeState.WARM for m in s["mounts"])
            and not any(
                m["state"] == VolumeState.SWITCH for m in s["mounts"]
            )
        ]
        self.assertTrue(warm_only_snaps)
        for snap in warm_only_snaps:
            self.assertEqual(len(snap["servable"]), 3)
        # 全程不得低于最低要求 2
        for snap in res["timeline"]:
            self.assertGreaterEqual(len(snap["servable"]), 2)

    def test_min_servable_equal_total_blocks_all_cutovers(self):
        nodes, volumes = min_servable_blocks_cutover()
        res = plan_rollout(nodes, volumes, min_servable=2)
        self.assertFalse(res["feasible"])
        diag = res["diagnosis"]
        self.assertEqual(diag["kind"], "min_servable")
        # 预热本身可行，失败只能出现在第一次尝试切换的拍
        self.assertGreaterEqual(diag["tick"], 1)


class TestInfeasibleCapacity(unittest.TestCase):
    def test_total_new_slots_below_replica_count(self):
        nodes, volumes = insufficient_new_capacity()
        res = plan_rollout(nodes, volumes, 1)
        self.assertFalse(res["feasible"])
        diag = res["diagnosis"]
        self.assertEqual(diag["kind"], "slots")
        self.assertEqual(diag["tick"], 0)
        self.assertIn("缺口", diag["detail"])

    def test_dynamic_starvation_reports_earliest_tick(self):
        """终态容量充足、逐卷都能预热，但维持可用数导致切换死锁。

        构造：new1 有 2 槽（终态放得下 2 卷），两卷 p=0、w=1，
        min_servable=2。预热本身不影响服务，但任何一卷进入切换都会
        让可服务副本数降到 1，因此没有任何可行的切换拍。
        """
        nodes = [
            {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
            {"id": "new1", "slots": 2, "runs_old": False, "runs_new": True},
        ]
        volumes = [
            {"id": "v1", "old_node": "old1", "preheat": 0, "switch": 1},
            {"id": "v2", "old_node": "old1", "preheat": 0, "switch": 1},
        ]
        res = plan_rollout(nodes, volumes, min_servable=2)
        self.assertFalse(res["feasible"])
        diag = res["diagnosis"]
        self.assertEqual(diag["kind"], "min_servable")
        self.assertGreaterEqual(diag["tick"], 1)

    def test_single_replica_cannot_keep_service_during_switch(self):
        nodes, volumes = single_replica_full_outage()
        res = plan_rollout(nodes, volumes, 1)
        self.assertFalse(res["feasible"])
        self.assertEqual(res["diagnosis"]["kind"], "min_servable")


class TestSimulateAndValidation(unittest.TestCase):
    def test_simulate_reproduces_planner_timeline(self):
        nodes, volumes = three_replica_interleaving()
        res = plan_rollout(nodes, volumes, 2)
        replayed = simulate(nodes, volumes, res["actions"])
        self.assertEqual(len(replayed), len(res["timeline"]))
        for a, b in zip(replayed, res["timeline"]):
            self.assertEqual(a["mounts"], b["mounts"])
            self.assertEqual(a["servable"], b["servable"])
            self.assertEqual(a["node_slots"], b["node_slots"])

    def test_validate_detects_slot_overflow(self):
        nodes, volumes = basic_two_nodes()
        res = plan_rollout(nodes, volumes, 1)
        # 找到 new1 已占满 2 槽的快照，再额外挂一条，制造 3 > 2 溢出
        full = next(
            s for s in res["timeline"]
            if s["node_slots"]["new1"]["used"]
            == s["node_slots"]["new1"]["slots"]
        )
        full["mounts"].append({
            "volume": "v1", "node": "new1",
            "mode": MountMode.RO, "state": VolumeState.WARM,
        })
        violations = validate_plan(nodes, volumes, 1, res["timeline"])
        self.assertTrue(any("槽位溢出" in x for x in violations))

    def test_validate_detects_duplicate_rw(self):
        nodes, volumes = basic_two_nodes()
        res = plan_rollout(nodes, volumes, 1)
        res["timeline"][0]["mounts"].append({
            "volume": "v1", "node": "new1",
            "mode": MountMode.RW, "state": VolumeState.SERVE,
        })
        violations = validate_plan(nodes, volumes, 1, res["timeline"])
        self.assertTrue(any("两个 RW" in x for x in violations))

    def test_simulate_rejects_cut_before_warm(self):
        nodes, volumes = basic_two_nodes()
        bad_actions = [{"starts": {"v1": "new1"}, "cuts": ["v1"]}]
        with self.assertRaises(ValueError):
            simulate(nodes, volumes, bad_actions)

    def test_simulate_rejects_slot_overcommit(self):
        nodes = [
            {"id": "old1", "slots": 2, "runs_old": True, "runs_new": False},
            {"id": "new1", "slots": 1, "runs_old": False, "runs_new": True},
        ]
        volumes = [
            {"id": "v1", "old_node": "old1", "preheat": 1, "switch": 1},
            {"id": "v2", "old_node": "old1", "preheat": 1, "switch": 1},
        ]
        bad_actions = [{"starts": {"v1": "new1", "v2": "new1"}, "cuts": []}]
        with self.assertRaises(ValueError):
            simulate(nodes, volumes, bad_actions)


class TestOptimality(unittest.TestCase):
    def test_matches_independent_bfs_on_fixed_instances(self):
        """规划器结果必须等于独立 BFS 求出的真实最优拍数。"""
        instances = [
            (*basic_two_nodes(), 1),
            (*slot_hold_during_wait(), 1),
            (*three_replica_interleaving(), 2),
            (*zero_cost_volumes(), 1),
        ]
        for nodes, volumes, min_serv in instances:
            with self.subTest(min_serv=min_serv):
                res = plan_rollout(nodes, volumes, min_serv)
                bfs = bfs_optimal_makespan(nodes, volumes, min_serv)
                self.assertIsNotNone(bfs)
                self.assertTrue(res["feasible"])
                self.assertEqual(res["makespan"], bfs)

    def test_matches_independent_bfs_on_randomized_instances(self):
        """随机小实例上，规划器拍数 == 独立 BFS 最优拍数。"""
        import random
        rng = random.Random(20261207)
        for _ in range(25):
            r = rng.randint(1, 3)
            nodes = [
                {"id": "old1", "slots": r,
                 "runs_old": True, "runs_new": False},
                {"id": "new1", "slots": rng.randint(1, r + 1),
                 "runs_old": False, "runs_new": True},
            ]
            if r >= 2:
                nodes.append({
                    "id": "new2", "slots": rng.randint(1, r),
                    "runs_old": False, "runs_new": True,
                })
            volumes = [
                {"id": f"v{i}", "old_node": "old1",
                 "preheat": rng.randint(0, 2),
                 "switch": rng.randint(0, 2)}
                for i in range(r)
            ]
            min_serv = rng.randint(1, r)
            res = plan_rollout(nodes, volumes, min_serv)
            bfs = bfs_optimal_makespan(nodes, volumes, min_serv)
            if bfs is None:
                self.assertFalse(res["feasible"])
            else:
                self.assertTrue(res["feasible"])
                self.assertEqual(res["makespan"], bfs)


def bfs_optimal_makespan(nodes, volumes, min_servable):
    """独立的 BFS 最优求解器（仅用于测试交叉验证）。

    与被测规划器相互独立地实现同一套状态机与约束，按拍做宽度优先
    搜索，首次到达全 SERVE 的层数即真实最小拍数；无解返回 None。
    """
    from collections import deque

    node_map = {n["id"]: n for n in nodes}
    vol_ids = [v["id"] for v in volumes]
    vol_map = {v["id"]: v for v in volumes}
    new_node_ids = [
        nid for nid, n in node_map.items() if n["runs_new"]
    ]

    init_state = tuple(
        (VolumeState.LEGACY, None, vol_map[vid]["preheat"])
        for vid in vol_ids
    )
    init_occ = {nid: 0 for nid in node_map}
    for v in volumes:
        if v["old_node"] is not None:
            init_occ[v["old_node"]] += 1

    def phase_of(state, i):
        return state[i][0]
    def countdown(state):
        out = []
        for phase, target, remaining in state:
            if phase in (VolumeState.WARM, VolumeState.SWITCH):
                if remaining <= 0:
                    out.append((
                        VolumeState.WAIT if phase == VolumeState.WARM
                        else VolumeState.SERVE, target, 0,
                    ))
                elif remaining - 1 == 0:
                    out.append((
                        VolumeState.WAIT if phase == VolumeState.WARM
                        else VolumeState.SERVE, target, 0,
                    ))
                else:
                    out.append((phase, target, remaining - 1))
            else:
                out.append((phase, target, remaining))
        return tuple(out)

    def servable_count(state, down):
        total = 0
        for i, (phase, _t, _r) in enumerate(state):
            if i in down:
                continue
            if phase in (VolumeState.LEGACY, VolumeState.WARM,
                         VolumeState.WAIT, VolumeState.SERVE):
                total += 1
        return total

    # 槽位占用完全由状态决定（LEGACY 占 old_node，其余占 target），
    # 故 visited 只需对状态去重；同状态更浅层（更少拍）必然占优。
    visited = {init_state}
    queue = deque([(init_state, dict(init_occ), 0)])

    while queue:
        state, occ, depth = queue.popleft()
        if all(phase_of(state, i) == VolumeState.SERVE
               for i in range(len(vol_ids))):
            return depth

        advanced = countdown(state)

        # 枚举每个 LEGACY 卷的动作：不启动 / 在某节点启动 /
        # preheat=0 时启动并即时切换
        options_per_legacy = []
        for i, vid in enumerate(vol_ids):
            if phase_of(advanced, i) != VolumeState.LEGACY:
                continue
            opts = [None]  # 不启动
            for nid in new_node_ids:
                opts.append(("start", i, nid, False))
                if vol_map[vid]["preheat"] == 0:
                    opts.append(("start", i, nid, True))
            options_per_legacy.append((i, opts))

        # WAIT 卷的切换子集
        wait_idxs = [
            i for i in range(len(vol_ids))
            if phase_of(advanced, i) == VolumeState.WAIT
        ]

        def expand(li, state2, occ2, down2, starts2, cuts2):
            if li == len(options_per_legacy):
                # 应用 WAIT 切换子集
                for mask in range(1 << len(wait_idxs)):
                    st3 = list(state2)
                    occ3 = dict(occ2)
                    down3 = set(down2)
                    cuts3 = list(cuts2)
                    ok = True
                    for k, wi in enumerate(wait_idxs):
                        if not (mask >> k) & 1:
                            continue
                        w = vol_map[vol_ids[wi]]["switch"]
                        # w>0 的切换本拍不可服务；w=0 当拍即 SERVE
                        if w > 0 and servable_count(
                            advanced, down3 | {wi}
                        ) < min_servable:
                            ok = False
                            break
                        down3.add(wi)
                        cuts3.append(vol_ids[wi])
                        old = vol_map[vol_ids[wi]]["old_node"]
                        if old is not None:
                            occ3[old] -= 1
                        st3[wi] = (
                            VolumeState.SERVE if w == 0
                            else VolumeState.SWITCH,
                            st3[wi][1], w,
                        )
                    if not ok:
                        continue
                    # 在落地后的最终状态上统计可服务数
                    final_servable = sum(
                        1 for phase, _t, _r in st3
                        if phase in (VolumeState.LEGACY, VolumeState.WARM,
                                     VolumeState.WAIT, VolumeState.SERVE)
                    )
                    if final_servable < min_servable:
                        continue
                    if any(u > node_map[n]["slots"]
                           for n, u in occ3.items()):
                        continue
                    nxt = tuple(st3)
                    if nxt not in visited:
                        visited.add(nxt)
                        queue.append((nxt, occ3, depth + 1))
                return

            i, opts = options_per_legacy[li]
            vid = vol_ids[i]
            for opt in opts:
                if opt is None:
                    expand(li + 1, state2, occ2, down2, starts2, cuts2)
                    continue
                _, _i, nid, instant = opt
                if occ2[nid] + 1 > node_map[nid]["slots"]:
                    continue
                st3 = list(state2)
                occ3 = dict(occ2)
                down3 = set(down2)
                cuts3 = list(cuts2)
                occ3[nid] += 1
                v = vol_map[vid]
                if instant:
                    # w=0 的即时切换当拍即 SERVE，不降低可服务数；
                    # 仅 w>0 时该卷本拍不可服务
                    if v["switch"] > 0 and servable_count(
                        advanced, down3 | {i}
                    ) < min_servable:
                        continue
                    down3.add(i)
                    cuts3.append(vid)
                    if v["old_node"] is not None:
                        occ3[v["old_node"]] -= 1
                    st3[i] = (
                        VolumeState.SERVE if v["switch"] == 0
                        else VolumeState.SWITCH, nid, v["switch"],
                    )
                elif v["preheat"] == 0:
                    st3[i] = (VolumeState.WAIT, nid, 0)
                else:
                    st3[i] = (VolumeState.WARM, nid, v["preheat"])
                expand(li + 1, tuple(st3), occ3, down3,
                       dict(starts2, **{vid: nid}), cuts3)

        expand(0, advanced, occ, set(), {}, [])

        # 小规模实例的安全上限，避免异常输入下无限膨胀
        if len(visited) > 200000:
            return None
    return None


class TestInputValidation(unittest.TestCase):
    def test_bad_min_servable(self):
        nodes, volumes = basic_two_nodes()
        with self.assertRaises(ValueError):
            plan_rollout(nodes, volumes, 0)
        with self.assertRaises(ValueError):
            plan_rollout(nodes, volumes, 99)

    def test_unknown_old_node(self):
        nodes, _ = basic_two_nodes()
        volumes = [
            {"id": "v1", "old_node": "ghost",
             "preheat": 1, "switch": 1},
        ]
        with self.assertRaises(ValueError):
            plan_rollout(nodes, volumes, 1)

    def test_duplicate_ids(self):
        nodes = [
            {"id": "n1", "slots": 1, "runs_old": True},
            {"id": "n1", "slots": 1, "runs_new": True},
        ]
        with self.assertRaises(ValueError):
            plan_rollout(nodes, [], 1)

    def test_negative_timings(self):
        nodes = [{"id": "n1", "slots": 1, "runs_new": True}]
        volumes = [{"id": "v1", "old_node": None,
                    "preheat": -1, "switch": 0}]
        with self.assertRaises(ValueError):
            plan_rollout(nodes, volumes, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
