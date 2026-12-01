"""树形时钟与最细公共区间扁平对照的逐步一致性测试。

每个场景都同时维护两套时钟：

* 树形 :class:`CausalClock`（按需细分、可折叠的规范形）；
* 扁平 :class:`FlatReferenceClock`（固定 2**D 网格上的身份集合 + 计数数组）。

每一步操作后立刻把树形时钟展开到同一网格，断言身份集合、逐叶子计数、
因果比较结论三者完全一致。场景覆盖题面要求的：分身被再次拆分、迟到
消息、祖先摘要在后代之后抵达、以及交错的消息/会合序列。
"""

import random
import unittest

from causal_clock import (
    CausalClock,
    FlatReferenceClock,
    clock_to_flat,
)

GRID_DEPTH = 6  # 2**6 = 64 个最细叶子，严格深于序列中可达的分叉深度


def _identity_max_depth(node) -> int:
    """身份树的最大分支深度（与扁平 prefix_len 的最大值对应）。"""
    if isinstance(node, int):
        return 0
    return 1 + max(_identity_max_depth(node[0]), _identity_max_depth(node[1]))


def _assert_matches(testcase, tree: CausalClock, flat: FlatReferenceClock):
    expanded = clock_to_flat(tree, flat.grid_depth)
    testcase.assertEqual(
        expanded.counts,
        flat.counts,
        msg=f"计数不一致: tree={tree.event!r} flat={flat.counts}",
    )
    testcase.assertEqual(
        expanded.owned,
        flat.owned,
        msg=f"身份不一致: tree={tree.identity!r} flat={sorted(flat.owned)}",
    )


def _assert_compare_matches(testcase, t1, t2, f1, f2):
    testcase.assertEqual(t1.compare(t2), f1.compare(f2))


class HandcraftedReplayTests(unittest.TestCase):
    def test_nested_fork_late_message_and_ancestor_snapshot(self):
        # ---- 初始化 ----
        tree_root = CausalClock()
        flat_root = FlatReferenceClock(GRID_DEPTH)
        _assert_matches(self, tree_root, flat_root)

        # 根上先记两个事件（分裂前的共享历史）。
        tree_root = tree_root.tick().tick()
        flat_root = flat_root.event().event()
        _assert_matches(self, tree_root, flat_root)

        # ---- 第一次分裂 ----
        ta, tb = tree_root.fork()
        fa, fb = flat_root.fork()
        for t, f in ((ta, fa), (tb, fb)):
            _assert_matches(self, t, f)

        # a 被再次拆分。
        ta1, ta2 = ta.fork()
        fa1, fa2 = fa.fork()
        for t, f in ((ta1, fa1), (ta2, fa2), (tb, fb)):
            _assert_matches(self, t, f)

        # 各自记本地事件，次数故意不同。
        ta1 = ta1.tick().tick()
        fa1 = fa1.event().event()
        ta2 = ta2.tick()
        fa2 = fa2.event()
        tb = tb.tick().tick().tick()
        fb = fb.event().event().event()
        for t, f in ((ta1, fa1), (ta2, fa2), (tb, fb)):
            _assert_matches(self, t, f)

        # ---- 消息交错：迟到的早期消息 ----
        late_from_a1 = ta1.send()          # 此刻的快照先存起来
        late_flat_a1 = FlatReferenceClock(
            fa1.grid_depth,
            set(fa1.owned),
            list(fa1.counts),
            dict(fa1.prefix_len),
        )
        # a1 继续产生事件后，旧消息才发给 b。
        ta1 = ta1.tick()
        fa1 = fa1.event()
        tb_after = tb.receive(late_from_a1)
        fb_after = fb.receive(late_flat_a1)
        _assert_matches(self, tb_after, fb_after)
        _assert_matches(self, ta1, fa1)

        # ---- 祖先摘要在后代摘要之后抵达 ----
        ancestor = ta2.send()              # 祖先摘要
        ancestor_flat = FlatReferenceClock(
            fa2.grid_depth,
            set(fa2.owned),
            list(fa2.counts),
            dict(fa2.prefix_len),
        )
        ta2 = ta2.tick().tick()
        fa2 = fa2.event().event()
        descendant = ta2.send()
        descendant_flat = FlatReferenceClock(
            fa2.grid_depth,
            set(fa2.owned),
            list(fa2.counts),
            dict(fa2.prefix_len),
        )
        # 先收后代。
        tb2 = tb_after.receive(descendant)
        fb2 = fb_after.receive(descendant_flat)
        _assert_matches(self, tb2, fb2)
        # 再收祖先：逐点 max，状态应保持不变。
        tb3 = tb2.receive(ancestor)
        fb3 = fb2.receive(ancestor_flat)
        _assert_matches(self, tb3, fb3)
        self.assertEqual(tb3.event, tb2.event)

        # ---- 会合：先合 a 的两个孙分身，再与 b 合 ----
        ta_joined = CausalClock.join(ta1, ta2)
        fa_joined = FlatReferenceClock.join(fa1, fa2)
        self.assertIsNotNone(ta_joined)
        self.assertIsNotNone(fa_joined)
        _assert_matches(self, ta_joined, fa_joined)

        whole = CausalClock.join(ta_joined, tb3)
        whole_flat = FlatReferenceClock.join(fa_joined, fb3)
        self.assertIsNotNone(whole)
        self.assertIsNotNone(whole_flat)
        _assert_matches(self, whole, whole_flat)
        # 全部会合后身份覆盖整棵树。
        self.assertEqual(whole.identity, 1)
        self.assertEqual(whole_flat.owned, set(range(2**GRID_DEPTH)))

        # 因果比较结论也必须一致。
        _assert_compare_matches(self, ta1, whole, fa1, whole_flat)
        _assert_compare_matches(self, tb3, whole, fb3, whole_flat)

    def test_overlap_rejection_keeps_flat_and_tree_in_sync(self):
        tree_root = CausalClock().tick()
        flat_root = FlatReferenceClock(GRID_DEPTH).event()
        ta, tb = tree_root.fork()
        fa, fb = flat_root.fork()
        child, _unused = ta.fork()
        fchild, _funused = fa.fork()
        _assert_matches(self, child, fchild)

        # ta 与 child 身份相交：两套模型都拒绝，且原值不变。
        self.assertIsNone(CausalClock.join(ta, child))
        self.assertIsNone(FlatReferenceClock.join(fa, fchild))
        _assert_matches(self, ta, fa)
        _assert_matches(self, child, fchild)

        # 不相交的 ta/tb 仍可正常会合。
        merged = CausalClock.join(ta, tb)
        merged_flat = FlatReferenceClock.join(fa, fb)
        self.assertIsNotNone(merged)
        _assert_matches(self, merged, merged_flat)


class RandomizedDifferentialTests(unittest.TestCase):
    """固定随机种子的差分测试：随机操作序列下两模型逐步一致。"""

    def test_random_operation_sequence(self):
        # 多个独立种子，每个种子驱动一长串试验，覆盖大量交错序列。
        for seed in (20261201, 777, 424242):
            rng = random.Random(seed)
            for trial in range(30):
                with self.subTest(seed=seed, trial=trial):
                    self._run_one_trial(rng)

    def _run_one_trial(self, rng: random.Random):
        trees: dict[str, CausalClock] = {"r": CausalClock()}
        flats: dict[str, FlatReferenceClock] = {
            "r": FlatReferenceClock(GRID_DEPTH)
        }
        messages: list[tuple[CausalClock, FlatReferenceClock]] = []

        def live_names():
            return sorted(trees)

        def assert_all():
            for name in trees:
                _assert_matches(self, trees[name], flats[name])

        for _step in range(60):
            names = live_names()
            choice = rng.randrange(6)
            if choice == 0 and len(names) >= 1:
                # fork：树形最大身份深度或网格深度耗尽则跳过，保证两侧
                # 在同一分叉深度停止、始终可在同一网格上逐点对照。
                name = rng.choice(names)
                tree_depth = _identity_max_depth(trees[name].identity)
                if (
                    flats[name].can_fork()
                    and tree_depth < GRID_DEPTH
                ):
                    t1, t2 = trees[name].fork()
                    f1, f2 = flats[name].fork()
                    trees.pop(name)
                    flats.pop(name)
                    trees[name + "L"] = t1
                    flats[name + "L"] = f1
                    trees[name + "R"] = t2
                    flats[name + "R"] = f2
            elif choice == 1:
                # 本地事件。
                name = rng.choice(names)
                trees[name] = trees[name].tick()
                flats[name] = flats[name].event()
            elif choice == 2 and messages:
                # 接收一条随机消息（含迟到消息，消息池从不强制有序）。
                name = rng.choice(names)
                idx = rng.randrange(len(messages))
                tm, fm = messages[idx]
                trees[name] = trees[name].receive(tm)
                flats[name] = flats[name].receive(fm)
            elif choice == 3:
                # 发送快照入池。
                name = rng.choice(names)
                messages.append(
                    (
                        trees[name].send(),
                        FlatReferenceClock(
                            flats[name].grid_depth,
                            set(flats[name].owned),
                            list(flats[name].counts),
                            dict(flats[name].prefix_len),
                        ),
                    )
                )
            elif choice == 4 and len(names) >= 2:
                # 尝试会合两个分身。
                n1, n2 = rng.sample(names, 2)
                overlap = bool(flats[n1].owned & flats[n2].owned)
                t_merged = CausalClock.join(trees[n1], trees[n2])
                f_merged = FlatReferenceClock.join(flats[n1], flats[n2])
                self.assertEqual(t_merged is None, f_merged is None)
                self.assertEqual(t_merged is None, overlap)
                if t_merged is not None:
                    # 覆盖守恒：会合后的可写叶子恰好是双方叶子的并集，
                    # 既不能凭空创造，也不能丢失。
                    expected_owned = flats[n1].owned | flats[n2].owned
                    self.assertEqual(f_merged.owned, expected_owned)
                    tree_owned = clock_to_flat(t_merged, GRID_DEPTH).owned
                    self.assertEqual(tree_owned, expected_owned)
                    new_name = n1 + "+" + n2
                    trees[new_name] = t_merged
                    flats[new_name] = f_merged
                    trees.pop(n1)
                    trees.pop(n2)
                    flats.pop(n1)
                    flats.pop(n2)
            elif choice == 5 and len(names) >= 2:
                # 随机抽两个做因果比较，结论必须一致。
                n1, n2 = rng.sample(names, 2)
                _assert_compare_matches(
                    self, trees[n1], trees[n2], flats[n1], flats[n2]
                )
            assert_all()

        # 序列结束后，所有存活时钟两两比较结论一致。
        names = live_names()
        for i, n1 in enumerate(names):
            for n2 in names[i + 1 :]:
                _assert_compare_matches(
                    self, trees[n1], trees[n2], flats[n1], flats[n2]
                )


if __name__ == "__main__":
    unittest.main()
