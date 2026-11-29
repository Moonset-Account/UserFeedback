"""容量预估引擎的通用场景测试。

覆盖：
* 正常预取/启动/切换/停止/清理全链路；
* 边界：用量恰好等于容量不算越限、跨挂载点副本各自计费；
* 交错：两个作业一升一降，共享层与独占层在同一时间点交织；
* 下载只占临时空间、展开需要额外空间；
* 参数与状态校验错误。

运行：python3 -m unittest discover -s tests -v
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
    StartContainer,
    StopContainer,
    SwitchContainer,
)


def _used_at(report, node, mount, time):
    matches = [s for s in report.timeline(node, mount) if s.time == time]
    if not matches:
        raise AssertionError(f"缺少 {node}/{mount} 在 t={time} 的采样")
    # 同一时间点可能有多条采样（多个原语操作），取最终状态
    return matches[-1].used


def _resident_at(report, node, mount, time):
    matches = [s for s in report.timeline(node, mount) if s.time == time]
    if not matches:
        raise AssertionError(f"缺少 {node}/{mount} 在 t={time} 的采样")
    return matches[-1].resident


class PrefetchStartCleanupFlowTest(unittest.TestCase):
    """正常链路：预取 -> 启动 -> 停止 -> 清理。"""

    def setUp(self):
        self.layers = [
            Layer("sha-base", size=100),
            Layer("sha-app", size=200),
        ]
        self.images = [Image("img-v1", ("sha-base", "sha-app"))]
        self.nodes = [
            Node("n1", (MountPoint("m1", capacity=1000),), capacity=2000)
        ]

    def test_full_flow_and_dedup(self):
        planner = CapacityPlanner(self.layers, self.images, self.nodes)
        report = planner.run(
            [
                PrefetchImage(
                    time=1,
                    node="n1",
                    mount="m1",
                    image="img-v1",
                    download_start=2,
                    download_end=3,
                    extract_end=4,
                    job="prefetch-v1",
                )
            ]
        )
        # t=2 下载中：仅临时空间
        self.assertEqual(_used_at(report, "n1", "m1", 2), 100 + 200)
        self.assertEqual(_resident_at(report, "n1", "m1", 2), 0)
        # t=3 下载完成，临时空间释放
        self.assertEqual(_used_at(report, "n1", "m1", 3), 0)
        # t=4 展开完成，驻留 300
        self.assertEqual(_resident_at(report, "n1", "m1", 4), 300)
        self.assertEqual(report.peak("n1", "m1").used, 300)
        self.assertEqual(report.peak("n1").used, 300)
        self.assertEqual(report.breaches, ())

        # 重复预取同一镜像：内容寻址去重，除初始采样外不产生任何状态变化
        report2 = planner.run(
            [
                PrefetchImage(
                    time=5,
                    node="n1",
                    mount="m1",
                    image="img-v1",
                    download_start=6,
                    download_end=7,
                    extract_end=8,
                    job="prefetch-again",
                )
            ]
        )
        self.assertTrue(all(s.time == 0 for s in report2.samples))
        # 引擎内累计驻留状态保持 300，可由当前占用者快照验证
        current = planner.snapshot_occupants("n1", "m1")
        self.assertEqual(sum(o.resident_size for o in current), 300)

        # 启动容器 -> 停止 -> 清理
        report3 = planner.run(
            [
                StartContainer(
                    time=9, container="c1", node="n1", mount="m1", image="img-v1"
                ),
                StopContainer(time=10, container="c1", node="n1"),
                CleanupLayer(
                    time=11,
                    node="n1",
                    mount="m1",
                    digests=("sha-base", "sha-app"),
                ),
            ]
        )
        self.assertEqual(_resident_at(report3, "n1", "m1", 9), 300)
        self.assertEqual(_resident_at(report3, "n1", "m1", 11), 0)
        records = {(r.digest, r.removed): r for r in report3.cleanup_records}
        self.assertTrue(records[("sha-base", True)].removed)
        self.assertTrue(records[("sha-app", True)].removed)
        self.assertEqual(records[("sha-base", True)].freed, 100)

    def test_cleanup_blocked_by_container_reference(self):
        planner = CapacityPlanner(
            self.layers,
            self.images,
            self.nodes,
            initial_copies=[
                LayerCopy("sha-base", "n1", "m1", 100),
                LayerCopy("sha-app", "n1", "m1", 200),
            ],
            initial_containers=[
                Container("c1", "n1", "m1", "img-v1"),
            ],
        )
        report = planner.run(
            [
                CleanupLayer(
                    time=1, node="n1", mount="m1", digests=("sha-base",)
                )
            ]
        )
        # 仍被容器引用，清理被跳过
        self.assertEqual(_resident_at(report, "n1", "m1", 1), 300)
        record = report.cleanup_records[0]
        self.assertFalse(record.removed)
        self.assertIn("c1", record.reason)


class BoundaryAndCrossMountTest(unittest.TestCase):
    """边界与跨挂载点计费。"""

    def test_used_equal_to_capacity_is_not_breach(self):
        layers = [Layer("s", size=100)]
        images = [Image("img", ("s",))]
        nodes = [Node("n1", (MountPoint("m1", capacity=100),), capacity=100)]
        planner = CapacityPlanner(
            layers,
            images,
            nodes,
            initial_copies=[LayerCopy("s", "n1", "m1", 100)],
        )
        report = planner.run([])
        self.assertEqual(report.peak("n1", "m1").used, 100)
        self.assertEqual(report.breaches, ())

    def test_cross_mount_copies_charged_independently(self):
        layers = [Layer("s", size=100)]
        images = [Image("img", ("s",))]
        nodes = [
            Node(
                "n1",
                (
                    MountPoint("a", capacity=500),
                    MountPoint("b", capacity=500),
                ),
                capacity=None,
            )
        ]
        planner = CapacityPlanner(
            layers,
            images,
            nodes,
            initial_copies=[
                LayerCopy("s", "n1", "a", 100),
                LayerCopy("s", "n1", "b", 100),
            ],
        )
        report = planner.run([])
        self.assertEqual(report.peak("n1", "a").used, 100)
        self.assertEqual(report.peak("n1", "b").used, 100)
        # 节点聚合把两个挂载点上的同名层各计一次
        self.assertEqual(report.peak("n1").used, 200)
        self.assertEqual(report.breaches, ())


class InterleavedJobsTest(unittest.TestCase):
    """交错场景：旧作业停止释放与新作业预取占用在同一时间点发生。"""

    def test_stop_and_prefetch_interleave_on_shared_layer(self):
        layers = [
            Layer("base", size=100),
            Layer("old", size=300),
            Layer("new", size=250),
        ]
        images = [
            Image("img-old", ("base", "old")),
            Image("img-new", ("base", "new")),
        ]
        nodes = [Node("n1", (MountPoint("m1", capacity=1000),))]
        planner = CapacityPlanner(
            layers,
            images,
            nodes,
            initial_copies=[
                LayerCopy("base", "n1", "m1", 100),
                LayerCopy("old", "n1", "m1", 300),
            ],
            initial_containers=[Container("c-old", "n1", "m1", "img-old")],
        )
        # 同一时间点 t=5：旧容器停止；新镜像预取（base 去重，只下载/展开 new）
        report = planner.run(
            [
                StopContainer(time=5, container="c-old", node="n1"),
                PrefetchImage(
                    time=5,
                    node="n1",
                    mount="m1",
                    image="img-new",
                    download_start=5,
                    download_end=6,
                    extract_end=7,
                    job="prefetch-new",
                ),
            ]
        )
        # 同 tick 内 stop(rank 1) 先于 download_start(rank 4)：
        # 停止后 400 -> 下载 new 临时占用 250 -> 采样 250（base+old 仍驻留 400）
        self.assertEqual(_used_at(report, "n1", "m1", 5), 400 + 250)
        self.assertEqual(_resident_at(report, "n1", "m1", 5), 400)
        # t=6 下载结束，临时释放
        self.assertEqual(_used_at(report, "n1", "m1", 6), 400)
        # t=7 展开 new：base/old/new 全部驻留（old 已无调用者但未清理）
        self.assertEqual(_resident_at(report, "n1", "m1", 7), 100 + 300 + 250)
        self.assertEqual(report.breaches, ())

        # 清理无主的 old，base 与 new 保留
        report2 = planner.run(
            [CleanupLayer(time=8, node="n1", mount="m1", digests=("old",))]
        )
        self.assertEqual(_resident_at(report2, "n1", "m1", 8), 100 + 250)


class DownloadTempSpaceTest(unittest.TestCase):
    """下载临时空间与展开额外空间的计费语义。"""

    def test_archive_smaller_than_layer_and_extract_adds_space(self):
        layers = [Layer("big", size=400, archive_size=40)]
        images = [Image("img", ("big",))]
        nodes = [Node("n1", (MountPoint("m1", capacity=1000),))]
        planner = CapacityPlanner(layers, images, nodes)
        report = planner.run(
            [
                PrefetchImage(
                    time=1,
                    node="n1",
                    mount="m1",
                    image="img",
                    download_start=2,
                    download_end=3,
                    extract_end=4,
                )
            ]
        )
        # 下载阶段只占 archive_size
        self.assertEqual(_used_at(report, "n1", "m1", 2), 40)
        self.assertEqual(report.timeline("n1", "m1")[1].temp, 40)
        # 下载完成释放临时空间
        self.assertEqual(_used_at(report, "n1", "m1", 3), 0)
        # 展开后驻留 400（额外空间），峰值取驻留
        self.assertEqual(_resident_at(report, "n1", "m1", 4), 400)
        self.assertEqual(report.peak("n1", "m1").used, 400)
        self.assertEqual(report.resident_peak("n1", "m1").resident, 400)

    def test_inflight_download_is_not_cleanable(self):
        layers = [Layer("big", size=400, archive_size=40)]
        images = [Image("img", ("big",))]
        nodes = [Node("n1", (MountPoint("m1", capacity=1000),))]
        planner = CapacityPlanner(layers, images, nodes)
        report = planner.run(
            [
                PrefetchImage(
                    time=1,
                    node="n1",
                    mount="m1",
                    image="img",
                    download_start=2,
                    download_end=4,
                    extract_end=5,
                    job="pf",
                ),
                CleanupLayer(time=3, node="n1", mount="m1", digests=("big",)),
            ]
        )
        # 清理先于下载结束执行（rank 0 < 5），下载中的层被保护
        record = report.cleanup_records[0]
        self.assertFalse(record.removed)
        self.assertIn("下载", record.reason)
        # 下载与展开仍正常完成
        self.assertEqual(_resident_at(report, "n1", "m1", 5), 400)


class SwitchRetentionTest(unittest.TestCase):
    """切换后旧层仍被本机别的作业引用时必须保留。"""

    def test_switch_keeps_layer_used_by_other_container(self):
        layers = [
            Layer("base", size=100),
            Layer("a", size=200),
            Layer("b", size=300),
        ]
        images = [
            Image("img-a", ("base", "a")),
            Image("img-b", ("base", "b")),
        ]
        nodes = [Node("n1", (MountPoint("m1", capacity=1000),))]
        planner = CapacityPlanner(
            layers,
            images,
            nodes,
            initial_copies=[
                LayerCopy("base", "n1", "m1", 100),
                LayerCopy("a", "n1", "m1", 200),
                LayerCopy("b", "n1", "m1", 300),
            ],
            initial_containers=[
                Container("c1", "n1", "m1", "img-a"),
                Container("c2", "n1", "m1", "img-a"),
            ],
        )
        report = planner.run(
            [
                SwitchContainer(
                    time=1, container="c1", node="n1", mount="m1", image="img-b"
                )
            ]
        )
        # c1 -> img-b；c2 仍引用 base+a。base、a、b 全部驻留
        self.assertEqual(_resident_at(report, "n1", "m1", 1), 600)
        occupants = {o.digest: o for o in planner.snapshot_occupants("n1", "m1")}
        self.assertEqual(occupants["base"].containers, ("c1", "c2"))
        self.assertEqual(occupants["a"].containers, ("c2",))
        self.assertEqual(occupants["b"].containers, ("c1",))

        # 清理 a 必须被 c2 阻止；随后停止 c2，再清理成功
        report2 = planner.run(
            [
                CleanupLayer(time=2, node="n1", mount="m1", digests=("a",)),
                StopContainer(time=3, container="c2", node="n1"),
                CleanupLayer(time=4, node="n1", mount="m1", digests=("a",)),
            ]
        )
        blocked, removed = report2.cleanup_records
        self.assertFalse(blocked.removed)
        self.assertTrue(removed.removed)
        self.assertEqual(removed.freed, 200)
        self.assertEqual(_resident_at(report2, "n1", "m1", 4), 100 + 300)


class ValidationTest(unittest.TestCase):
    """输入与状态校验。"""

    def _basic(self):
        return (
            [Layer("s", size=100)],
            [Image("img", ("s",))],
            [Node("n1", (MountPoint("m1", capacity=1000),))],
        )

    def test_start_requires_resident_copy(self):
        layers, images, nodes = self._basic()
        planner = CapacityPlanner(layers, images, nodes)
        with self.assertRaisesRegex(ValueError, "没有驻留副本"):
            planner.run(
                [StartContainer(time=1, container="c", node="n1", mount="m1", image="img")]
            )

    def test_switch_unknown_container(self):
        layers, images, nodes = self._basic()
        planner = CapacityPlanner(layers, images, nodes)
        with self.assertRaisesRegex(ValueError, "容器不存在"):
            planner.run(
                [SwitchContainer(time=1, container="x", node="n1", mount="m1", image="img")]
            )

    def test_duplicate_container_start(self):
        layers, images, nodes = self._basic()
        planner = CapacityPlanner(
            layers,
            images,
            nodes,
            initial_copies=[LayerCopy("s", "n1", "m1", 100)],
            initial_containers=[Container("c", "n1", "m1", "img")],
        )
        with self.assertRaisesRegex(ValueError, "不能重复启动"):
            planner.run(
                [StartContainer(time=1, container="c", node="n1", mount="m1", image="img")]
            )

    def test_unknown_mount_and_layer(self):
        layers, images, nodes = self._basic()
        planner = CapacityPlanner(layers, images, nodes)
        with self.assertRaisesRegex(ValueError, "未知挂载点"):
            planner.run(
                [
                    PrefetchImage(
                        time=1,
                        node="n1",
                        mount="nope",
                        image="img",
                        download_start=2,
                        download_end=3,
                        extract_end=4,
                    )
                ]
            )
        with self.assertRaisesRegex(ValueError, "未定义的层"):
            CapacityPlanner(
                [Layer("ok", size=1)],
                [Image("bad", ("missing",))],
                nodes,
            )

    def test_bad_prefetch_timeline(self):
        layers, images, nodes = self._basic()
        planner = CapacityPlanner(layers, images, nodes)
        with self.assertRaisesRegex(ValueError, "download_start"):
            PrefetchImage(
                time=5,
                node="n1",
                mount="m1",
                image="img",
                download_start=1,
                download_end=2,
                extract_end=3,
            )
        with self.assertRaisesRegex(ValueError, "时间线"):
            PrefetchImage(
                time=1,
                node="n1",
                mount="m1",
                image="img",
                download_start=2,
                download_end=5,
                extract_end=3,
            )


if __name__ == "__main__":
    unittest.main()
