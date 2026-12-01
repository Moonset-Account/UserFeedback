"""地址翻译引擎的语义、边界、交错与优先级测试。

除了针对题面每条要求的显式断言外，本文件还包含一个“逐字节枚举”的独立
预言机：在坐标很小的合成树上对每个整数字节位置独立枚举全部候选路径并按
同一优先级分类，再与区间引擎的分段结果逐字节比对，从而验证切分/合并/
分类没有遗漏或多算（区间引擎本身绝不逐字节展开）。
"""

import os
import random
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from address_translation import (  # noqa: E402
    DeviceTree,
    Node,
    PathStep,
    RootPath,
    Route,
    Segment,
    Status,
    Window,
    _Leaf,
    _decide_cell,
    _merge_adjacent,
    maximal_status_runs,
    translate,
)


# ---------------------------------------------------------------------------
# 通用断言与逐字节预言机
# ---------------------------------------------------------------------------


def assert_tiles(testcase: unittest.TestCase, segments, address: int, size: int) -> None:
    """段列表必须左闭右开、首尾相接、恰好覆盖 [address, address+size)。"""
    testcase.assertGreater(len(segments), 0)
    testcase.assertEqual(segments[0].start, address)
    testcase.assertEqual(segments[-1].end, address + size)
    for prev, nxt in zip(segments, segments[1:]):
        testcase.assertEqual(
            prev.end, nxt.start,
            f"段之间存在空隙或重叠: {prev.start:#x}-{prev.end:#x} 与 "
            f"{nxt.start:#x}-{nxt.end:#x}",
        )
    for seg in segments:
        testcase.assertGreater(seg.end, seg.start)


def oracle_byte(tree: DeviceTree, start: str, pos: int):
    """独立的逐字节路径枚举预言机，返回 (Status, 根位置集合或 None)。"""
    layers = tree.translation_layers(start)
    outcomes = []

    def rec(k: int, p: int) -> None:
        if k == len(layers):
            outcomes.append(("resolved", p))
            return
        node = layers[k]
        table = node.ranges
        if table is None:  # 缺失表 -> 未决
            outcomes.append(("unknown", node.name))
            return
        if len(table) == 0:  # 空表 -> 恒等
            rec(k + 1, p)
            return
        hits = [
            w for w in table
            if w.length > 0 and w.child <= p < w.child + w.length
        ]
        if not hits:
            outcomes.append(("unmapped", node.name))
            return
        for w in hits:
            rec(k + 1, p + w.offset)

    rec(0, pos)
    resolved = {p for kind, p in outcomes if kind == "resolved"}
    has_unknown = any(kind == "unknown" for kind, _ in outcomes)
    if len(resolved) >= 2:
        return Status.AMBIGUOUS, resolved
    if has_unknown:
        return Status.UNKNOWN, None
    if resolved:
        return Status.DETERMINED, resolved
    return Status.UNMAPPED, None


def assert_matches_oracle(testcase, tree: DeviceTree, start: str, address: int, size: int):
    segments = translate(tree, start, address, size)
    assert_tiles(testcase, segments, address, size)
    for p in range(address, address + size):
        seg = next(s for s in segments if s.start <= p < s.end)
        expected_status, expected_roots = oracle_byte(tree, start, p)
        testcase.assertIs(
            seg.status, expected_status,
            f"字节 {p:#x} 状态不一致: 引擎={seg.status.value} 预言机={expected_status.value} "
            f"(段 [{seg.start:#x},{seg.end:#x}))",
        )
        delta = p - seg.start
        if expected_status is Status.DETERMINED:
            expected_root = next(iter(expected_roots))
            got_root = seg.root_start + delta
            testcase.assertEqual(
                got_root, expected_root,
                f"字节 {p:#x} 根地址不一致: 引擎={got_root:#x} 预言机={expected_root:#x}",
            )
            testcase.assertEqual(len(seg.paths), 1)
        elif expected_status is Status.AMBIGUOUS:
            got_roots = {path.root_start + delta for path in seg.paths}
            testcase.assertEqual(
                got_roots, expected_roots,
                f"字节 {p:#x} 歧义根集合不一致: {got_roots!r} vs {expected_roots!r}",
            )
            testcase.assertGreaterEqual(len(seg.paths), 2)
        elif expected_status is Status.UNKNOWN:
            testcase.assertEqual(seg.paths, ())
            testcase.assertTrue(seg.undecided, f"字节 {p:#x} 未知段缺少未决原因")
        else:
            testcase.assertEqual(seg.paths, ())
            testcase.assertTrue(seg.dead, f"字节 {p:#x} 未映射段缺少止步原因")
    return segments


def make_tree(nodes: dict, root_name: str = "root") -> DeviceTree:
    return DeviceTree(nodes, root_name)


# ---------------------------------------------------------------------------
# 显式语义场景
# ---------------------------------------------------------------------------


class TestBasicMapping(unittest.TestCase):
    def test_single_window_inside_is_determined(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(child=0x1000, parent=0x200000, length=0x1000, index=0),
        ])
        tree = make_tree({"root": root, "bus": bus})
        segs = translate(tree, "bus", 0x1000, 0x1000)
        assert_tiles(self, segs, 0x1000, 0x1000)
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertIs(s.status, Status.DETERMINED)
        self.assertEqual((s.start, s.end), (0x1000, 0x2000))
        self.assertEqual((s.root_start, s.root_end), (0x200000, 0x201000))
        self.assertEqual(len(s.paths), 1)
        self.assertEqual(len(s.paths[0].routes), 1)
        step = s.paths[0].routes[0].steps[0]
        self.assertEqual((step.node, step.kind, step.window_index), ("bus", "window", 0))

    def test_half_open_boundaries(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x1000, 0x200000, 0x1000, index=0),
        ])
        tree = make_tree({"root": root, "bus": bus})
        # 恰好等于整个窗口：左闭右开，应完整映射到父窗口。
        segs = translate(tree, "bus", 0x1000, 0x1000)
        self.assertEqual((segs[0].root_start, segs[0].root_end), (0x200000, 0x201000))
        # 窗口最后一个字节 [0x1fff, 0x2000) 也属于窗口。
        segs = translate(tree, "bus", 0x1FFF, 1)
        s = segs[0]
        self.assertIs(s.status, Status.DETERMINED)
        self.assertEqual((s.root_start, s.root_end), (0x200FFF, 0x201000))

    def test_boundary_at_right_edge_owned_by_next_window(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x0000, 0x100000, 0x1000, index=0),  # [0,0x1000)
            Window(0x1000, 0x200000, 0x1000, index=1),  # [0x1000,0x2000)
        ])
        tree = make_tree({"root": root, "bus": bus})
        # 请求 [0xF00, 0x2000)，在 0x1000 处跨窗，右端恰好是第二窗右边界。
        segs = translate(tree, "bus", 0xF00, 0x1100)
        assert_tiles(self, segs, 0xF00, 0x1100)
        self.assertEqual([(s.start, s.end) for s in segs],
                         [(0xF00, 0x1000), (0x1000, 0x2000)])
        self.assertEqual((segs[0].root_start, segs[0].root_end), (0x100F00, 0x101000))
        self.assertEqual((segs[1].root_start, segs[1].root_end), (0x200000, 0x201000))
        self.assertEqual(segs[1].paths[0].routes[0].steps[0].window_index, 1)

    def test_zero_length_window_provides_no_path(self):
        root = Node("root")
        # 零长度窗口与真实窗口并存：零窗口被忽略，不产生路径/边界。
        bus = Node("bus", parent=root, ranges=[
            Window(0x0, 0x999999, 0, index=0),
            Window(0x1000, 0x200000, 0x1000, index=1),
        ])
        tree = make_tree({"root": root, "bus": bus})
        segs = translate(tree, "bus", 0x1000, 0x100)
        self.assertEqual(len(segs), 1)
        self.assertIs(segs[0].status, Status.DETERMINED)
        self.assertEqual(segs[0].paths[0].routes[0].steps[0].window_index, 1)

        # 表非空但全部是零长度窗口 => 没有任何可用路径 => 未映射。
        bus.ranges = [Window(0x1000, 0x200000, 0, index=0)]
        segs = translate(tree, "bus", 0x1000, 0x100)
        self.assertEqual(len(segs), 1)
        self.assertIs(segs[0].status, Status.UNMAPPED)
        self.assertEqual(segs[0].dead[0].reason, "no_covering_window")

    def test_empty_table_is_identity_through_multiple_layers(self):
        root = Node("root", address_cells=2, size_cells=2)
        mid = Node("mid", parent=root, ranges=[])
        bus = Node("bus", parent=mid, ranges=[])
        tree = make_tree({"root": root, "mid": mid, "bus": bus})
        segs = translate(tree, "bus", 0x1234, 0x100)
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertIs(s.status, Status.DETERMINED)
        self.assertEqual((s.root_start, s.root_end), (0x1234, 0x1334))
        kinds = [st.kind for st in s.paths[0].routes[0].steps]
        self.assertEqual(kinds, ["identity", "identity"])

    def test_missing_table_is_unknown(self):
        root = Node("root")
        bus = Node("bus", parent=root)  # ranges 默认 None => 缺失表
        tree = make_tree({"root": root, "bus": bus})
        segs = translate(tree, "bus", 0x1000, 0x100)
        assert_tiles(self, segs, 0x1000, 0x100)
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertIs(s.status, Status.UNKNOWN)
        self.assertEqual(s.paths, ())
        self.assertEqual(len(s.undecided), 1)
        self.assertEqual(s.undecided[0].node, "bus")
        self.assertEqual(s.undecided[0].reason, "missing_ranges")
        self.assertEqual(s.undecided[0].steps[-1].kind, "missing")

    def test_gap_in_nonempty_table_is_unmapped(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x1000, 0x200000, 0x1000, index=0),
        ])
        tree = make_tree({"root": root, "bus": bus})
        for address, size in ((0x0, 0x1000), (0x9000, 0x100)):
            segs = translate(tree, "bus", address, size)
            assert_tiles(self, segs, address, size)
            self.assertTrue(all(s.status is Status.UNMAPPED for s in segs),
                            f"query [{address:#x},+{size:#x}) 应全部未映射")
            self.assertTrue(all(s.dead for s in segs))

    def test_zero_size_request_has_no_segments(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[Window(0, 0, 0x100, index=0)])
        tree = make_tree({"root": root, "bus": bus})
        self.assertEqual(translate(tree, "bus", 0x10, 0), [])


class TestCrossWindowAndOverlap(unittest.TestCase):
    def test_adjacent_windows_request_becomes_several_root_segments(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x1000 * i, 0x100000 + 0x1000 * i, 0x1000, index=i)
            for i in range(4)
        ])
        tree = make_tree({"root": root, "bus": bus})
        segs = translate(tree, "bus", 0x500, 0x3000)  # [0x500, 0x3500)
        assert_tiles(self, segs, 0x500, 0x3000)
        self.assertEqual([(s.start, s.end) for s in segs], [
            (0x500, 0x1000), (0x1000, 0x2000), (0x2000, 0x3000), (0x3000, 0x3500),
        ])
        expected_roots = [
            (0x100500, 0x101000),
            (0x101000, 0x102000),
            (0x102000, 0x103000),
            (0x103000, 0x103500),
        ]
        self.assertEqual([(s.root_start, s.root_end) for s in segs], expected_roots)
        self.assertTrue(all(s.status is Status.DETERMINED for s in segs))
        # 四个根段在根总线上首尾相接，拼成连续的 [0x100500, 0x103500)。
        self.assertEqual(segs[0].root_start, 0x100500)
        self.assertEqual(segs[-1].root_end, 0x103500)

    def test_many_tiled_windows_count_and_speed(self):
        n = 1000
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x1000 * i, 0x4000_0000 + 0x1000 * i, 0x1000, index=i)
            for i in range(n)
        ])
        tree = make_tree({"root": root, "bus": bus})
        t0 = time.perf_counter()
        segs = translate(tree, "bus", 0, n * 0x1000)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 10.0, f"千窗口处理耗时异常: {elapsed:.2f}s")
        assert_tiles(self, segs, 0, n * 0x1000)
        self.assertEqual(len(segs), n)
        self.assertEqual(segs[0].root_start, 0x4000_0000)
        self.assertEqual(segs[-1].root_end, 0x4000_0000 + n * 0x1000)

    def test_overlapping_windows_genuine_ambiguity_keeps_two_paths(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x0000, 0x100000, 0x10000, index=0),  # 覆盖 [0,0x10000)
            Window(0x1000, 0x200000, 0x2000, index=1),   # 覆盖 [0x1000,0x3000)
        ])
        tree = make_tree({"root": root, "bus": bus})
        segs = translate(tree, "bus", 0x1000, 0x1000)  # 完全在重叠区
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertIs(s.status, Status.AMBIGUOUS)
        self.assertIsNone(s.root_start)
        self.assertIsNone(s.root_end)
        self.assertEqual(len(s.paths), 2)
        # 按根地址排序后的两条确定路径。
        self.assertEqual(
            [(p.root_start, p.root_end) for p in s.paths],
            [(0x101000, 0x102000), (0x200000, 0x201000)],
        )
        chain_ids = [
            p.routes[0].steps[0].window_index for p in s.paths
        ]
        self.assertEqual(chain_ids, [0, 1])  # 两条路径分别来自两个重叠窗口

    def test_overlap_edge_splits_determined_and_ambiguous(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x0000, 0x100000, 0x10000, index=0),
            Window(0x1000, 0x200000, 0x2000, index=1),
        ])
        tree = make_tree({"root": root, "bus": bus})
        segs = translate(tree, "bus", 0x0, 0x2000)  # [0,0x2000) 跨过重叠起点 0x1000
        assert_tiles(self, segs, 0, 0x2000)
        self.assertEqual([s.status for s in segs],
                         [Status.DETERMINED, Status.AMBIGUOUS])
        self.assertEqual((segs[0].start, segs[0].end), (0, 0x1000))
        self.assertEqual((segs[0].root_start, segs[0].root_end), (0x100000, 0x101000))
        amb = segs[1]
        self.assertEqual((amb.start, amb.end), (0x1000, 0x2000))
        self.assertEqual(len(amb.paths), 2)


class TestConvergenceAndPriority(unittest.TestCase):
    def _convergence_tree(self, ambiguous: bool = False, extra_overlap: bool = False):
        root = Node("root", address_cells=2, size_cells=2)
        pbus_ranges = [
            Window(0x100000, 0xF00000, 0x10000, index=0),
            Window(
                0x200000,
                0x200000 if ambiguous else 0xF01000,
                0x2000,
                index=1,
            ),
        ]
        if extra_overlap:
            # 在 pbus 层再加一个与 P1 重叠但平移不同的窗口，制造第三条根路径。
            pbus_ranges.append(Window(0x200000, 0x300000, 0x1000, index=2))
        pbus = Node("pbus", address_cells=1, size_cells=1, parent=root, ranges=pbus_ranges)
        soc = Node("soc", address_cells=1, size_cells=1, parent=pbus, ranges=[
            Window(0x000000, 0x100000, 0x10000, index=0),
            Window(0x1000, 0x200000, 0x2000, index=1),
        ])
        return make_tree({"root": root, "pbus": pbus, "soc": soc})

    def test_sub_layer_conflict_converges_at_root_and_merges(self):
        # 题面明确要求保留的用例：子层两个重叠窗口看似冲突，经祖先链后
        # 两条链到达完全相同的根地址 => 合并为一个确定解释，但两条链保留。
        tree = self._convergence_tree(ambiguous=False)
        segs = translate(tree, "soc", 0x1000, 0x1000)
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertIs(s.status, Status.DETERMINED)
        self.assertEqual((s.root_start, s.root_end), (0xF01000, 0xF02000))
        self.assertEqual(len(s.paths), 1)  # 同根解释合并
        path = s.paths[0]
        self.assertEqual(len(path.routes), 2)  # 两条祖先链都保留
        chains = [
            [(st.node, st.kind, st.window_index) for st in r.steps]
            for r in path.routes
        ]
        self.assertIn(
            [("soc", "window", 0), ("pbus", "window", 0)], chains)
        self.assertIn(
            [("soc", "window", 1), ("pbus", "window", 1)], chains)
        self.assertTrue(all(r.offset == 0xF00000 for r in path.routes))

    def test_final_addresses_differ_reports_ambiguous_two_paths(self):
        tree = self._convergence_tree(ambiguous=True)
        segs = translate(tree, "soc", 0x1000, 0x1000)
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertIs(s.status, Status.AMBIGUOUS)
        self.assertEqual(len(s.paths), 2)
        self.assertEqual(
            sorted((p.root_start, p.root_end) for p in s.paths),
            [(0x200000, 0x201000), (0xF01000, 0xF02000)],
        )

    def test_two_same_root_routes_merge_while_third_differs_is_ambiguous(self):
        # 三条已确定路径：前两条在根层汇合（合并为一个 RootPath，含 2 条链），
        # 第三条根地址不同 => 整体歧义，共两个根解释。
        tree = self._convergence_tree(ambiguous=False, extra_overlap=True)
        segs = translate(tree, "soc", 0x1000, 0x1000)
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertIs(s.status, Status.AMBIGUOUS)
        self.assertEqual(len(s.paths), 2)
        by_root = {p.root_start: p for p in s.paths}
        self.assertEqual(set(by_root), {0xF01000, 0x300000})
        self.assertEqual(len(by_root[0xF01000].routes), 2)  # 汇合的两条链
        self.assertEqual(len(by_root[0x300000].routes), 1)  # 额外分歧路径

    def test_unknown_plus_unmapped_mix_reports_unknown(self):
        # 一条分支在中间层落入空隙（未映射），另一条分支到达缺失表层（未决）
        # => 按优先级报未知。
        root = Node("root")
        top = Node("top", parent=root, ranges=None)  # 缺失表
        mid = Node("mid", parent=top, ranges=[
            Window(0x200000, 0x500000, 0x2000, index=0),  # 只覆盖 B 到达区
        ])
        soc = Node("soc", parent=mid, ranges=[
            Window(0x000000, 0x100000, 0x10000, index=0),  # A: -> mid [0x101000,...) 空隙
            Window(0x1000, 0x200000, 0x2000, index=1),   # B: -> mid [0x200000,...) 命中
        ])
        tree = make_tree({"root": root, "top": top, "mid": mid, "soc": soc})
        segs = translate(tree, "soc", 0x1000, 0x1000)
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertIs(s.status, Status.UNKNOWN)
        self.assertEqual([r.node for r in s.undecided], ["top"])
        self.assertEqual([r.node for r in s.dead], ["mid"])

    def test_classifier_precedence_unit(self):
        def leaf(kind, offset=0, steps=(), node="n", reason=None):
            return _Leaf(0, 0x10, kind, offset, tuple(steps), node, reason)

        # 两条已确定且不同 + 未决 => 歧义优先。
        seg, _ = _decide_cell(0, 0x10, [
            leaf("resolved", 100), leaf("resolved", 200), leaf("unknown", reason="missing_ranges"),
        ])
        self.assertIs(seg.status, Status.AMBIGUOUS)
        self.assertEqual(len(seg.paths), 2)

        # 一条确定 + 一条未决 => 未知（“尚有未决路径则报未知”）。
        seg, _ = _decide_cell(0, 0x10, [
            leaf("resolved", 100), leaf("unknown", reason="missing_ranges"),
        ])
        self.assertIs(seg.status, Status.UNKNOWN)

        # 未决 + 未映射 => 未知。
        seg, _ = _decide_cell(0, 0x10, [
            leaf("unknown", reason="missing_ranges"),
            leaf("unmapped", reason="no_covering_window"),
        ])
        self.assertIs(seg.status, Status.UNKNOWN)

        # 两条同根确定链 => 确定且合并为一个 RootPath、两条 route。
        seg, _ = _decide_cell(0, 0x10, [
            leaf("resolved", 100, steps=(PathStep("soc", "window", 0),)),
            leaf("resolved", 100, steps=(PathStep("soc", "window", 1),)),
        ])
        self.assertIs(seg.status, Status.DETERMINED)
        self.assertEqual(len(seg.paths), 1)
        self.assertEqual(len(seg.paths[0].routes), 2)

        # 只有未映射 => 未映射。
        seg, _ = _decide_cell(0, 0x10, [
            leaf("unmapped", reason="no_covering_window"),
        ])
        self.assertIs(seg.status, Status.UNMAPPED)


class TestSparseAndHuge(unittest.TestCase):
    def test_astronomical_sparse_window_boundary_split(self):
        huge_c = 1 << 120
        huge_len = 1 << 100
        edge = huge_c + huge_len
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(huge_c, huge_c, huge_len, index=0),  # 恒等平移的超大稀疏窗
        ])
        tree = make_tree({"root": root, "bus": bus})
        # 请求跨过该超大窗口的右边界，两侧各 16 字节；不能逐字节展开。
        segs = translate(tree, "bus", edge - 0x10, 0x20)
        assert_tiles(self, segs, edge - 0x10, 0x20)
        self.assertEqual([s.status for s in segs], [Status.DETERMINED, Status.UNMAPPED])
        self.assertEqual((segs[0].start, segs[0].end), (edge - 0x10, edge))
        self.assertEqual((segs[0].root_start, segs[0].root_end), (edge - 0x10, edge))
        self.assertEqual((segs[1].start, segs[1].end), (edge, edge + 0x10))

    def test_huge_request_size_does_not_expand(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[Window(0, 0, 1 << 100, index=0)])
        tree = make_tree({"root": root, "bus": bus})
        size = 1 << 90  # 若逐字节展开将需要天文数字内存
        t0 = time.perf_counter()
        segs = translate(tree, "bus", 0, size)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 5.0)
        self.assertEqual(len(segs), 1)
        self.assertIs(segs[0].status, Status.DETERMINED)
        self.assertEqual((segs[0].root_start, segs[0].root_end), (0, size))


class TestStatusRunsAndOracleDifferential(unittest.TestCase):
    def test_maximal_status_runs_group_same_status(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x0000, 0x100000, 0x10000, index=0),
            Window(0x1000, 0x200000, 0x2000, index=1),
        ])
        tree = make_tree({"root": root, "bus": bus})
        segs = translate(tree, "bus", 0x0, 0x2000)
        runs = maximal_status_runs(segs)
        self.assertEqual([(r.status, r.start, r.end) for r in runs], [
            (Status.DETERMINED, 0x0, 0x1000),
            (Status.AMBIGUOUS, 0x1000, 0x2000),
        ])

        # 跨 4 个首尾相接窗口但全部确定：粗粒度状态段合并为一整段，
        # 内部仍保留 4 个边界段。
        bus2 = Node("bus2", parent=root, ranges=[
            Window(0x1000 * i, 0x100000 + 0x1000 * i, 0x1000, index=i)
            for i in range(4)
        ])
        tree2 = make_tree({"root": root, "bus2": bus2})
        segs2 = translate(tree2, "bus2", 0x500, 0x3000)
        runs2 = maximal_status_runs(segs2)
        self.assertEqual(len(runs2), 1)
        self.assertIs(runs2[0].status, Status.DETERMINED)
        self.assertEqual((runs2[0].start, runs2[0].end), (0x500, 0x3500))
        self.assertEqual(len(runs2[0].segments), 4)

    def test_oracle_single_layer_mixed_overlap_adjacent_gap_zero(self):
        root = Node("root")
        bus = Node("bus", parent=root, ranges=[
            Window(0x00, 0x100, 0x08, index=0),  # [0,8) -> [256,264)
            Window(0x08, 0x200, 0x08, index=1),  # [8,16) -> [512,520)
            Window(0x0C, 0x300, 0x08, index=2),  # [12,20) -> [768,776)，与 W1 在 [12,16) 重叠
            Window(0x1E, 0x999, 0x00, index=3),  # 30 处零长度窗口
        ])
        tree = make_tree({"root": root, "bus": bus})
        assert_matches_oracle(self, tree, "bus", 0, 32)

    def test_oracle_convergence_tiny(self):
        root = Node("root")
        mid = Node("mid", parent=root, ranges=[
            Window(0x0A, 0x32, 0x0A, index=0),  # [10,20) -> [50,60)
            Window(0x14, 0x34, 0x04, index=1),  # [20,24) -> [52,56)
        ])
        soc = Node("soc", parent=mid, ranges=[
            Window(0x00, 0x0A, 0x08, index=0),  # [0,8) -> [10,18)
            Window(0x02, 0x14, 0x04, index=1),  # [2,6) -> [20,24)
        ])
        tree = make_tree({"root": root, "mid": mid, "soc": soc})
        # 聚焦汇合点：字节 2、3 两条链都落到根字节 52、53。
        segs = assert_matches_oracle(self, tree, "soc", 2, 2)
        self.assertEqual(len(segs), 1)
        self.assertIs(segs[0].status, Status.DETERMINED)
        self.assertEqual((segs[0].root_start, segs[0].root_end), (52, 54))
        self.assertEqual(len(segs[0].paths[0].routes), 2)
        # 更大范围的差分，覆盖相邻/重叠/空隙等所有交错。
        assert_matches_oracle(self, tree, "soc", 0, 26)

    def test_oracle_unknown_mix_and_pure_states(self):
        # 未知 + 未映射混合树（与 TestConvergenceAndPriority 同构的小规模）。
        root = Node("root")
        top = Node("top", parent=root, ranges=None)
        mid = Node("mid", parent=top, ranges=[Window(0x14, 0x50, 0x08, index=0)])
        soc = Node("soc", parent=mid, ranges=[
            Window(0x00, 0x0A, 0x10, index=0),
            Window(0x02, 0x14, 0x08, index=1),
        ])
        tree = make_tree({"root": root, "top": top, "mid": mid, "soc": soc})
        assert_matches_oracle(self, tree, "soc", 2, 2)
        assert_matches_oracle(self, tree, "soc", 0, 32)

        # 纯恒等层。
        ident = Node("ident", parent=root, ranges=[])
        tree_id = make_tree({"root": root, "ident": ident})
        assert_matches_oracle(self, tree_id, "ident", 0, 20)

        # 纯缺失表。
        missing = Node("missing", parent=root)
        tree_m = make_tree({"root": root, "missing": missing})
        segs = assert_matches_oracle(self, tree_m, "missing", 0, 10)
        self.assertTrue(all(s.status is Status.UNKNOWN for s in segs))

    def test_oracle_three_layer_identity_middle_and_overlap(self):
        root = Node("root")
        a = Node("a", parent=root, ranges=[Window(0, 0x100, 0x40, index=0)])  # [0,64)->[256,320)
        b = Node("b", parent=a, ranges=[])  # 中间恒等层
        c = Node("c", parent=b, ranges=[
            Window(0x00, 0x00, 0x20, index=0),   # [0,32) 恒等
            Window(0x10, 0x40, 0x20, index=1),  # [16,48)->[64,96)，与 W0 在 [16,32) 重叠
        ])
        tree = make_tree({"root": root, "a": a, "b": b, "c": c})
        assert_matches_oracle(self, tree, "c", 0, 64)


class TestDemoScript(unittest.TestCase):
    def test_synthetic_demo_script_runs(self):
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        script = os.path.join(root_dir, "scripts", "synthetic_demo.py")
        proc = subprocess.run(
            [sys.executable, script], cwd=root_dir,
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, f"demo 脚本失败:\n{proc.stderr}")
        self.assertIn("SMOKE OK", proc.stdout)


class TestSegmentMerge(unittest.TestCase):
    def test_equal_signature_adjacent_segments_merge_and_extend_root(self):
        step = (PathStep("bus", "window", 0, child=0, parent=0x100, length=0x10),)
        a = Segment(0, 8, Status.DETERMINED, 0x100, 0x108,
                    (RootPath(0x100, 0x108, (Route(step, 0x100),)),))
        b = Segment(8, 16, Status.DETERMINED, 0x108, 0x110,
                    (RootPath(0x108, 0x110, (Route(step, 0x100),)),))
        merged = _merge_adjacent([a, b])
        self.assertEqual(len(merged), 1)
        m = merged[0]
        self.assertEqual((m.start, m.end), (0, 16))
        self.assertEqual((m.root_start, m.root_end), (0x100, 0x110))
        self.assertEqual(len(m.paths[0].routes), 1)

    def test_different_offset_adjacent_segments_do_not_merge(self):
        step0 = (PathStep("bus", "window", 0),)
        step1 = (PathStep("bus", "window", 1),)
        a = Segment(0, 8, Status.DETERMINED, 0x100, 0x108,
                    (RootPath(0x100, 0x108, (Route(step0, 0x100),)),))
        b = Segment(8, 16, Status.DETERMINED, 0x208, 0x210,
                    (RootPath(0x208, 0x210, (Route(step1, 0x200),)),))
        merged = _merge_adjacent([a, b])
        self.assertEqual(len(merged), 2)


def _build_random_tree(rng: random.Random):
    """构造随机但合法的 1-3 层树，表状态在具体窗口/空表/缺失/全零间抽取。"""
    root = Node("root", address_cells=1, size_cells=1)
    nodes = {"root": root}
    n_layers = rng.randint(1, 3)
    parent = root
    for li in range(n_layers):
        name = f"L{li}"
        state = rng.choice(["windows", "windows", "windows", "empty", "missing", "allzero"])
        if state == "empty":
            ranges = []
        elif state == "missing":
            ranges = None
        elif state == "allzero":
            ranges = [Window(rng.randint(0, 20), rng.randint(0, 20), 0, index=0)]
        else:
            ranges = []
            for i in range(rng.randint(1, 5)):
                ranges.append(Window(
                    child=rng.randint(0, 24),
                    parent=rng.randint(0, 60),
                    length=rng.randint(1, 12),
                    index=i,
                ))
        node = Node(name, address_cells=1, size_cells=1, parent=parent, ranges=ranges)
        nodes[name] = node
        parent = node
    return DeviceTree(nodes, "root"), f"L{n_layers - 1}"


class TestRandomizedOracleDifferential(unittest.TestCase):
    def test_seeded_random_trees_match_pointwise_oracle(self):
        rng = random.Random(20261202)
        for iteration in range(80):
            tree, start = _build_random_tree(rng)
            address = rng.randint(0, 24)
            size = rng.randint(1, 36)
            with self.subTest(iteration=iteration, start=start, address=address, size=size):
                assert_matches_oracle(self, tree, start, address, size)


if __name__ == "__main__":
    unittest.main(verbosity=2)
