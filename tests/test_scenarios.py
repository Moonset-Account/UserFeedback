"""题面规定的正常场景与边界条件测试（手工构造的确定性序列）。"""

import copy
import unittest

from causal_clock import CausalClock, IdentityOverlapError, clock_to_flat


class ForkTickReceiveTests(unittest.TestCase):
    def test_root_fork_splits_identity_but_not_events(self):
        root = CausalClock().tick()  # 根上先有一个事件，计数 = 1
        left, right = root.fork()
        self.assertEqual(left.identity, (1, 0))
        self.assertEqual(right.identity, (0, 1))
        # 分裂不制造事件：双方事件计数与父时钟相同。
        self.assertEqual(left.event, 1)
        self.assertEqual(right.event, 1)
        # 两个分身身份互不覆盖。
        self.assertTrue(left.can_join(right))

    def test_tick_increments_all_owned_blocks(self):
        root = CausalClock()
        left, _ = root.fork()
        left = left.tick().tick()
        # 左半区全部叶子计数为 2，右半区仍为 0。
        self.assertEqual(left.event, (2, 0))

    def test_nested_fork_splits_each_owned_block(self):
        root = CausalClock()
        a, b = root.fork()
        a = a.tick()
        al, ar = a.fork()  # 分身被再次拆分
        # a 的身份 (1,0) 再平分：左分身拿 ((1,0),0)，右分身拿 ((0,1),0)。
        self.assertEqual(al.identity, ((1, 0), 0))
        self.assertEqual(ar.identity, ((0, 1), 0))
        # 再次拆分同样不制造事件，事件计数原样共享。
        self.assertEqual(al.event, a.event)
        self.assertEqual(ar.event, a.event)
        # 三个存活分身身份两两互不覆盖。
        self.assertTrue(al.can_join(ar))
        self.assertTrue(al.can_join(b))
        self.assertTrue(ar.can_join(b))

    def test_receive_takes_pointwise_max_only(self):
        root = CausalClock()
        a, b = root.fork()
        a = a.tick()
        b = b.tick().tick()
        merged = a.receive(b.send())
        # 左半取 a 的 1，右半取 b 的 2。
        self.assertEqual(merged.event, (1, 2))
        # 接收不改变自己的可写身份。
        self.assertEqual(merged.identity, a.identity)

    def test_receive_never_grants_foreign_identity(self):
        root = CausalClock()
        a, b = root.fork()
        b = b.tick()
        before = a.identity
        a2 = a.receive(b.send())
        # 即使消息带着 b 的身份快照，a 的可写区间也不得扩张。
        self.assertEqual(a2.identity, before)
        self.assertEqual(a.identity, before)
        # a 收到的事件树是 (0,1)：左半仍为 0，右半为 b 的 1。
        self.assertEqual(a2.event, (0, 1))
        # a 再记一次事件只能写自己的左半：左半 0->1，右半保持 1；
        # 两侧都为 1，按兄弟等值规则折叠回整块整数 1。
        self.assertEqual(a2.tick().event, 1)

    def test_receive_is_idempotent_and_order_independent(self):
        root = CausalClock()
        a, b = root.fork()
        a = a.tick()
        b = b.tick()
        once = a.receive(b.send())
        twice = once.receive(b.send())
        self.assertEqual(once, twice)
        # 反方向接收得到对称的逐点结果。
        rev = b.receive(a.send())
        self.assertEqual(rev.event, once.event)
        self.assertNotEqual(rev.identity, once.identity)

    def test_late_message_after_more_local_events(self):
        root = CausalClock()
        a, b = root.fork()
        early = a.tick().send()          # a 的早期消息
        b = b.tick().tick()
        b2 = b.receive(early)            # 迟到消息才到
        # 右半保留 b 自己的 2，左半补上 a 的 1。
        self.assertEqual(b2.event, (1, 2))

    def test_ancestor_snapshot_arriving_after_descendant(self):
        root = CausalClock()
        a, b = root.fork()
        a = a.tick()
        ancestor = a.send()               # 祖先摘要（左半计数 1）
        a = a.tick().tick()               # 后代继续产生事件（左半计数 3）
        descendant = a.send()
        # 先收后代、再收祖先：祖先被逐点 max 吸收，状态不再变化。
        first = b.receive(descendant)
        second = first.receive(ancestor)
        self.assertEqual(first.event, second.event)
        # 后代摘要含全部 3 次事件；先收后代再收祖先，逐点 max 后
        # 左半为 3、b 的右半仍为 0。
        self.assertEqual(second.event, (3, 0))


class JoinTests(unittest.TestCase):
    def test_join_unites_disjoint_identity_and_maxes_events(self):
        root = CausalClock()
        a, b = root.fork()
        a = a.tick()
        b = b.tick().tick()
        merged = CausalClock.join(a, b)
        self.assertIsNotNone(merged)
        self.assertEqual(merged.identity, 1)
        self.assertEqual(merged.event, (1, 2))

    def test_join_rejects_overlapping_identity_and_keeps_both_intact(self):
        root = CausalClock()
        a, b = root.fork()
        child, _sibling = a.fork()      # child 的身份是 a 的子集 => 有交集
        a_snapshot = copy.deepcopy(a)
        child_snapshot = copy.deepcopy(child)
        result = CausalClock.join(a, child)
        self.assertIsNone(result)
        # 双方时钟与原时钟完全一致（不可变 + 拒绝）。
        self.assertEqual(a, a_snapshot)
        self.assertEqual(child, child_snapshot)
        with self.assertRaises(IdentityOverlapError):
            CausalClock.join_or_raise(a, child)

    def test_join_rejects_identical_identity(self):
        root = CausalClock().tick()
        # 未经 fork 的同一身份副本，写身份完全重合。
        duplicate = CausalClock(root.identity, root.event)
        self.assertFalse(root.can_join(duplicate))
        self.assertIsNone(CausalClock.join(root, duplicate))

    def test_join_does_not_gain_identity_from_prior_message(self):
        root = CausalClock()
        a, b = root.fork()
        # a 收过 b 的消息，但这不会让 a 获得 b 的身份；
        # 随后 a 与 b 正式会合时，身份仍是两块的并集，且会合前身份不变。
        a_knows = a.receive(b.tick().send())
        self.assertEqual(a_knows.identity, (1, 0))
        merged = CausalClock.join(a_knows, b)
        self.assertEqual(merged.identity, 1)

    def test_join_after_nested_fork_reassembles_full_identity(self):
        root = CausalClock()
        a, b = root.fork()
        al, ar = a.fork()
        al = al.tick()
        ar = ar.tick()
        b = b.tick()
        # 先合回 a 的两个孙分身，再与 b 会合。
        a_again = CausalClock.join(al, ar)
        self.assertIsNotNone(a_again)
        self.assertEqual(a_again.identity, (1, 0))
        whole = CausalClock.join(a_again, b)
        self.assertEqual(whole.identity, 1)
        # 左半两个孙分身各 +1，逐点 max 后左半为 1，右半为 1。
        self.assertEqual(whole.event, 1)


class CausalityCompareTests(unittest.TestCase):
    def test_ordering_and_equality(self):
        root = CausalClock()
        a, b = root.fork()
        a1 = a.tick()
        self.assertEqual(root.compare(a1), -1)
        self.assertEqual(a1.compare(root), 1)
        self.assertEqual(a1.compare(CausalClock(a1.identity, a1.event)), 0)
        self.assertTrue(root.happens_before(a1))
        self.assertTrue(a1.happens_before(a1))

    def test_concurrent_intervals_report_none(self):
        root = CausalClock()
        a, b = root.fork()
        a = a.tick()
        b = b.tick()
        self.assertIsNone(a.compare(b))
        self.assertTrue(a.is_concurrent_with(b))
        # 收过对方消息后形成共同后代，则重新可比。
        joined_view = a.receive(b.send())
        self.assertEqual(a.compare(joined_view), -1)
        self.assertEqual(b.compare(joined_view), -1)


class ImmutabilityTests(unittest.TestCase):
    def test_operations_return_new_clocks(self):
        root = CausalClock()
        before = root.to_dict()
        a, b = root.fork()
        _ = a.tick()
        _ = a.receive(b.send())
        self.assertEqual(root.to_dict(), before)
        self.assertIsNot(a, root)

    def test_clock_equality_and_hashing(self):
        c1 = CausalClock((1, 0), (1, 0))
        c2 = CausalClock((1, 0), (1, 0))
        self.assertEqual(c1, c2)
        self.assertEqual(hash(c1), hash(c2))
        self.assertEqual(len({c1, c2}), 1)


class FlatExpansionTests(unittest.TestCase):
    def test_tree_expands_to_expected_leaf_grid(self):
        clock = CausalClock(((1, 0), (0, 1)), ((3, 0), (0, 2)))
        flat = clock_to_flat(clock, 2)
        self.assertEqual(flat.counts, [3, 0, 0, 2])
        self.assertEqual(flat.owned, {0, 3})

    def test_uniform_blocks_expand_to_repeated_values(self):
        flat = clock_to_flat(CausalClock(1, (1, 2)), 2)
        self.assertEqual(flat.counts, [1, 1, 2, 2])
        self.assertEqual(flat.owned, {0, 1, 2, 3})


if __name__ == "__main__":
    unittest.main()
