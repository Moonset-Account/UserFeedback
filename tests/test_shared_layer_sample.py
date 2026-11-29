"""题面核心样例：两份镜像共用同一层、该层又在两个不同挂载点。

场景布局（节点 n1，挂载点 a 与 b）：

* 层：S=300（共享层）、A=200（旧版独占）、B=250（新版独占）
* 镜像：img-v1=(S, A)，img-v2=(S, B) —— 两份镜像共用层 S
* 初始副本：S 同时落在挂载点 a 和 b（跨挂载点各占一份空间），
  A 在两个挂载点上各有一份
* 容器：c1 在 a 上跑 img-v1，c2 在 b 上跑 img-v1
* 滚动替换：预取 img-v2 到 a -> c1 切换到 img-v2 -> 清理旧层

校验点：
1. 预取下载的临时空间与展开后的驻留分别在挂载点 a 触发越限，
   越限记录能列出仍在占用空间的层及调用者（容器/预取作业）；
2. 同一摘要 S 在两个挂载点上各自计费，节点聚合计两份；
3. 切换后 S 仍被 c1（新版也含 S）与 c2（b 上旧版）引用，清理被阻止；
4. 旧层 A 在 a 上失去引用后可被清理，越限随之解除；b 全程不受影响。
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from capacity_planner import (
    CapacityPlanner,
    CleanupLayer,
    Container,
    Image,
    Layer,
    LayerCopy,
    MountPoint,
    Node,
    PrefetchImage,
    SwitchContainer,
)


def build_planner(mount_a_capacity=600, mount_b_capacity=1000, node_capacity=None):
    layers = [
        Layer("sha-S", size=300),
        Layer("sha-A", size=200),
        Layer("sha-B", size=250),
    ]
    images = [
        Image("img-v1", ("sha-S", "sha-A")),
        Image("img-v2", ("sha-S", "sha-B")),
    ]
    nodes = [
        Node(
            "n1",
            (
                MountPoint("a", capacity=mount_a_capacity),
                MountPoint("b", capacity=mount_b_capacity),
            ),
            capacity=node_capacity,
        )
    ]
    initial_copies = [
        # 共享层 S 在两个不同挂载点上的实际副本
        LayerCopy("sha-S", "n1", "a", 300),
        LayerCopy("sha-S", "n1", "b", 300),
        LayerCopy("sha-A", "n1", "a", 200),
        LayerCopy("sha-A", "n1", "b", 200),
    ]
    initial_containers = [
        Container("c1", "n1", "a", "img-v1"),
        Container("c2", "n1", "b", "img-v1"),
    ]
    return CapacityPlanner(
        layers, images, nodes,
        initial_copies=initial_copies,
        initial_containers=initial_containers,
    )


class SharedLayerTwoMountsTest(unittest.TestCase):
    def test_initial_layout_charges_shared_layer_twice_at_node_level(self):
        planner = build_planner()
        report = planner.run([])
        # 挂载点各自计费
        self.assertEqual(report.peak("n1", "a").used, 500)
        self.assertEqual(report.peak("n1", "b").used, 500)
        # 节点聚合：同一摘要 S 在两个挂载点各占 300
        self.assertEqual(report.peak("n1").used, 1000)
        self.assertEqual(report.breaches, ())

    def test_rolling_replacement_breach_and_attribution(self):
        planner = build_planner()
        report = planner.run(
            [
                PrefetchImage(
                    time=10,
                    node="n1",
                    mount="a",
                    image="img-v2",
                    download_start=10,
                    download_end=11,
                    extract_end=12,
                    job="prefetch-v2",
                ),
                SwitchContainer(
                    time=20, container="c1", node="n1", mount="a", image="img-v2"
                ),
            ]
        )

        # -- 时序驻留与临时空间 ---------------------------------------
        a_timeline = report.timeline("n1", "a")
        by_time = {s.time: s for s in a_timeline}
        # t=10 下载中：原驻留 500 + B 的临时 250
        self.assertEqual(by_time[10].resident, 500)
        self.assertEqual(by_time[10].temp, 250)
        self.assertEqual(by_time[10].used, 750)
        # t=11 下载完成，临时空间释放
        self.assertEqual(by_time[11].temp, 0)
        self.assertEqual(by_time[11].used, 500)
        # t=12 展开完成，B 额外占用驻留
        self.assertEqual(by_time[12].resident, 750)
        self.assertEqual(by_time[12].used, 750)
        # t=20 切换不改变占用（S 被新旧镜像共享，A 暂时无主但未清理）
        self.assertEqual(by_time[20].used, 750)

        # -- 峰值 ------------------------------------------------------
        peak_a = report.peak("n1", "a")
        self.assertEqual(peak_a.used, 750)
        # t=10、t=12、t=20 均为 750，并列峰值取最晚采样 t=20（切换不改变用量）
        self.assertEqual(peak_a.time, 20)
        self.assertEqual(report.resident_peak("n1", "a").resident, 750)
        # 节点峰值 = a 750 + b 500
        self.assertEqual(report.peak("n1").used, 1250)
        # 挂载点 b 全程无越限
        self.assertEqual(report.breaches_for("n1", "b"), ())

        # -- 越限归因：t=10 下载临时空间越限 ----------------------------
        breaches_a = report.breaches_for("n1", "a")
        # t=10（下载临时）、t=12（展开驻留）越限；t=20 切换不改变用量，仍越限
        breach_times = [b.time for b in breaches_a]
        self.assertEqual(breach_times, [10, 12, 20])
        first = breaches_a[0]
        self.assertEqual(first.capacity, 600)
        self.assertEqual(first.used, 750)
        self.assertEqual(first.overage, 150)
        occupants = {o.digest: o for o in first.occupants}
        self.assertEqual(set(occupants), {"sha-S", "sha-A", "sha-B"})
        # 仍在占用的层及调用者
        self.assertEqual(occupants["sha-S"].mount, "a")
        self.assertEqual(occupants["sha-S"].containers, ("c1",))
        self.assertIn("container:c1", occupants["sha-S"].jobs)
        self.assertEqual(occupants["sha-A"].containers, ("c1",))
        # B 此刻只有下载临时占用、尚未展开
        self.assertEqual(occupants["sha-B"].resident_size, 0)
        self.assertEqual(occupants["sha-B"].temp_size, 250)
        self.assertTrue(occupants["sha-B"].prefetch)
        self.assertEqual(occupants["sha-B"].jobs, ("prefetch-v2",))
        # 报告查询入口返回同一份归因
        self.assertEqual(
            {o.digest for o in report.occupants_at(10, "n1", "a")},
            {"sha-S", "sha-A", "sha-B"},
        )

        # t=12 的越限中 B 已展开为驻留
        occupants_12 = {
            o.digest: o for o in report.breaches_for("n1", "a")[1].occupants
        }
        self.assertEqual(occupants_12["sha-B"].resident_size, 250)
        self.assertEqual(occupants_12["sha-B"].temp_size, 0)

    def test_cleanup_unblocks_capacity_but_shared_layer_is_protected(self):
        planner = build_planner()
        planner.run(
            [
                PrefetchImage(
                    time=10,
                    node="n1",
                    mount="a",
                    image="img-v2",
                    download_start=10,
                    download_end=11,
                    extract_end=12,
                    job="prefetch-v2",
                ),
                SwitchContainer(
                    time=20, container="c1", node="n1", mount="a", image="img-v2"
                ),
            ]
        )
        report = planner.run(
            [
                # a 上的 A 已无容器引用，可清理；S 仍被 c1 引用，阻止清理
                CleanupLayer(
                    time=30,
                    node="n1",
                    mount="a",
                    digests=("sha-A", "sha-S"),
                ),
                # b 上的 S 仍被 c2 引用，跨挂载点独立判断，同样阻止
                CleanupLayer(time=31, node="n1", mount="b", digests=("sha-S",)),
            ]
        )
        records = {(r.mount, r.digest): r for r in report.cleanup_records}
        self.assertTrue(records[("a", "sha-A")].removed)
        self.assertEqual(records[("a", "sha-A")].freed, 200)
        self.assertFalse(records[("a", "sha-S")].removed)
        self.assertIn("c1", records[("a", "sha-S")].reason)
        self.assertFalse(records[("b", "sha-S")].removed)
        self.assertIn("c2", records[("b", "sha-S")].reason)

        # 清理后 a: S(300)+B(250)=550，回到容量 600 以内，不再有新越限
        final_a = report.timeline("n1", "a")[-1]
        self.assertEqual(final_a.time, 31)
        self.assertEqual(final_a.used, 550)
        self.assertFalse(final_a.exceeded)
        # b 完全不受 a 上替换影响
        final_b = report.timeline("n1", "b")[-1]
        self.assertEqual(final_b.used, 500)

        # 当前占用者全景：a 上 S/B 归 c1；b 上 S/A 归 c2
        occ_a = {o.digest: o for o in planner.snapshot_occupants("n1", "a")}
        self.assertEqual(set(occ_a), {"sha-S", "sha-B"})
        self.assertEqual(occ_a["sha-S"].containers, ("c1",))
        occ_b = {o.digest: o for o in planner.snapshot_occupants("n1", "b")}
        self.assertEqual(set(occ_b), {"sha-S", "sha-A"})
        self.assertEqual(occ_b["sha-S"].containers, ("c2",))


class NodeLevelCapacityTest(unittest.TestCase):
    """节点级容量：跨挂载点的同名层副本在节点聚合视图中各计一次。"""

    def test_node_capacity_breach_lists_both_mount_copies(self):
        # a/b 容量放宽避免挂载点级越限；节点容量 550：
        # 两个挂载点各 500（S 300 + A 200），节点聚合 1000 越限
        planner = build_planner(
            mount_a_capacity=1000, mount_b_capacity=1000, node_capacity=550
        )
        report = planner.run([])
        node_breaches = report.breaches_for("n1")
        self.assertTrue(node_breaches)
        breach = node_breaches[0]
        self.assertIsNone(breach.mount)
        self.assertEqual(breach.used, 1000)
        self.assertEqual(breach.overage, 450)
        # 占用全景包含两个挂载点上的 S 副本（同摘要跨挂载点各计一次）
        s_copies = [o for o in breach.occupants if o.digest == "sha-S"]
        self.assertEqual(sorted(o.mount for o in s_copies), ["a", "b"])
        self.assertEqual(sum(o.total_size for o in s_copies), 600)
        # 挂载点级没有越限
        self.assertEqual(report.breaches_for("n1", "a"), ())
        self.assertEqual(report.breaches_for("n1", "b"), ())


if __name__ == "__main__":
    unittest.main()
