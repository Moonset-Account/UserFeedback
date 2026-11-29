"""keymigration 的单元测试：正常场景、边界与交错（键环抢占临时键）情况。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from keymigration import (  # noqa: E402
    Commit,
    ForeignKey,
    InfeasibleError,
    Move,
    Problem,
    ReplayError,
    Row,
    plan_migration,
    replay,
)


def resolve(snap, key):
    """在给定快照中解析一个键（当前键或可读别名）指向的行。"""
    for rid, k in snap.keys.items():
        if k == key:
            return rid
    return snap.readable_aliases.get(key)


def ring_problem():
    """两个联动键环 A<->B、C<->D，经立即外键互联，共用一个临时键 9。"""
    return Problem(
        rows=(
            Row("A", 1, 2),
            Row("B", 2, 1),
            Row("C", 3, 4),
            Row("D", 4, 3),
        ),
        foreign_keys=(
            ForeignKey("fk_a_c", "A", "C"),
            ForeignKey("fk_c_a", "C", "A"),
        ),
        temp_keys=(9,),
        max_updates_per_commit=2,
        observation_window=1,
    )


class TestChainsAndBounds(unittest.TestCase):
    def test_chain_with_window_takes_two_commits(self):
        # A@1->2, B@2->3；观察窗 W=1 时同提交级联被别名阻止。
        p = Problem(
            rows=(Row("A", 1, 2), Row("B", 2, 3)),
            max_updates_per_commit=2,
            observation_window=1,
        )
        plan = plan_migration(p)
        self.assertEqual(plan.commit_count, 2)
        self.assertEqual(plan.snapshots[1].readable_aliases, {2: "B"})
        self.assertEqual(plan.snapshots[-1].keys, {"A": 2, "B": 3})

    def test_chain_without_window_cascades_in_one_commit(self):
        # W=0：同一提交内有序级联（B 先让位，A 再进入）。
        p = Problem(
            rows=(Row("A", 1, 2), Row("B", 2, 3)),
            max_updates_per_commit=2,
            observation_window=0,
        )
        plan = plan_migration(p)
        self.assertEqual(plan.commit_count, 1)
        self.assertEqual(len(plan.commits[0].moves), 2)

    def test_update_bound_serializes_independent_moves(self):
        rows = (Row("A", 1, 3), Row("B", 2, 4))
        p1 = Problem(rows=rows, max_updates_per_commit=1, observation_window=0)
        self.assertEqual(plan_migration(p1).commit_count, 2)
        p2 = Problem(rows=rows, max_updates_per_commit=2, observation_window=0)
        self.assertEqual(plan_migration(p2).commit_count, 1)

    def test_every_commit_respects_update_bound(self):
        p = ring_problem()
        plan = plan_migration(p)
        for c in plan.commits:
            self.assertLessEqual(
                len(c.moves) + len(c.fk_updates), p.max_updates_per_commit
            )


class TestCyclesAndTempKeys(unittest.TestCase):
    def test_cycle_needs_temp_key(self):
        p = Problem(
            rows=(Row("A", 1, 2), Row("B", 2, 1)),
            temp_keys=(9,),
            max_updates_per_commit=2,
            observation_window=1,
        )
        plan = plan_migration(p)
        # A->9, B->1, A->2：观察窗 W=1 下每步依赖上一步别名过期。
        self.assertEqual(plan.commit_count, 3)
        self.assertEqual(plan.snapshots[-1].keys, {"A": 2, "B": 1})
        self.assertTrue(any(9 in s.keys.values() for s in plan.snapshots))
        # 第一步后旧键成为可读别名。
        first = plan.snapshots[1]
        self.assertEqual(len(first.readable_aliases), 1)
        [(alias_key, alias_row)] = first.readable_aliases.items()
        self.assertEqual(resolve(first, alias_key), alias_row)

    def test_cycle_without_temp_key_infeasible(self):
        p = Problem(
            rows=(Row("A", 1, 2), Row("B", 2, 1)),
            max_updates_per_commit=4,
            observation_window=0,
        )
        with self.assertRaises(InfeasibleError) as ctx:
            plan_migration(p)
        msg = "; ".join(ctx.exception.conflicts)
        self.assertIn("键环", msg)

    def test_temp_key_must_not_be_target(self):
        p = Problem(rows=(Row("A", 1, 9),), temp_keys=(9,))
        with self.assertRaises(InfeasibleError):
            plan_migration(p)


class TestInterlockedRings(unittest.TestCase):
    """题面要求的样例：两个联动键环抢占同一个临时键，核对中间可见性。"""

    def test_interlocked_rings_share_one_temp_key(self):
        p = ring_problem()
        plan = plan_migration(p)

        # 最少提交数：每个环需 3 次提交（进临时键、让位、归位），
        # 临时键 9 被两环串行抢占（含 1 次提交的别名保留），共 6 次。
        self.assertEqual(plan.commit_count, 6)

        final = plan.snapshots[-1]
        self.assertEqual(final.keys, {"A": 2, "B": 1, "C": 4, "D": 3})
        self.assertEqual(final.fk_values, {"fk_a_c": 4, "fk_c_a": 2})

        # 中间可见性：每个已提交快照上，两个立即外键都可解析到原行。
        for snap in plan.snapshots:
            self.assertEqual(resolve(snap, snap.fk_values["fk_a_c"]), "C")
            self.assertEqual(resolve(snap, snap.fk_values["fk_c_a"]), "A")

        # 目标行停在临时键上时，引用方的外键跟随到临时键。
        self.assertTrue(
            any(9 in snap.fk_values.values() for snap in plan.snapshots)
        )

        # 两个环的旧键都经历过可读别名阶段（观察窗内旧键仍指向原行）。
        alias_keys = set()
        for snap in plan.snapshots:
            alias_keys.update(snap.readable_aliases)
        self.assertTrue(alias_keys & {1, 2})
        self.assertTrue(alias_keys & {3, 4})

        # 临时键同一时刻至多被一行占用：两环无法并行，只能串行。
        for snap in plan.snapshots:
            self.assertLessEqual(list(snap.keys.values()).count(9), 1)

        # 规划结果可被独立回放复现。
        snaps = replay(p, plan.commits)
        self.assertEqual(len(snaps), plan.commit_count + 1)
        self.assertEqual(snaps[-1].keys, final.keys)

    def test_second_ring_waits_for_temp_key_release(self):
        p = ring_problem()
        plan = plan_migration(p)
        # 找到临时键 9 换手的边界：同一提交内 9 不会被两行先后占用，
        # 且 9 腾空后还有一个快照的别名保留期，之后才被第二环占用。
        occupants = [
            next((rid for rid, k in s.keys.items() if k == 9), None)
            for s in plan.snapshots
        ]
        self.assertEqual(occupants[0], None)
        first = next(i for i, o in enumerate(occupants) if o is not None)
        first_row = occupants[first]
        # 第一个占用者离开后，9 不是立即可用：存在一个快照 9 既无人占用
        # 又仍是可读别名（观察窗保留）。
        leave = next(
            i for i in range(first, len(occupants)) if occupants[i] != first_row
        )
        self.assertIn(9, plan.snapshots[leave].readable_aliases)
        self.assertEqual(plan.snapshots[leave].readable_aliases[9], first_row)
        # 后续若 9 再次被占用，占用者属于另一个环。
        later = [o for o in occupants[leave:] if o is not None]
        if later:
            ring_of = {"A": 1, "B": 1, "C": 2, "D": 2}
            self.assertNotEqual(ring_of[later[0]], ring_of[first_row])


class TestForeignKeySemantics(unittest.TestCase):
    BASE = dict(
        rows=(Row("A", 1, 2), Row("C", 5, 5)),
        foreign_keys=(ForeignKey("fk", "C", "A"),),
    )

    def test_immediate_fk_same_commit_when_bound_allows(self):
        # W=0、上限 2：移动与外键更新必须同事提交，1 次完成。
        p = Problem(**self.BASE, max_updates_per_commit=2, observation_window=0)
        plan = plan_migration(p)
        self.assertEqual(plan.commit_count, 1)
        c = plan.commits[0]
        self.assertEqual(len(c.moves), 1)
        self.assertEqual(len(c.fk_updates), 1)

    def test_immediate_fk_infeasible_when_bound_too_small(self):
        # W=0、上限 1：移动与外键更新无法同事提交，别名又不存在 -> 不可行。
        p = Problem(**self.BASE, max_updates_per_commit=1, observation_window=0)
        with self.assertRaises(InfeasibleError):
            plan_migration(p)

    def test_immediate_fk_alias_bridges_window(self):
        # W=1、上限 1：先移动（旧键别名兜底一个快照），再更新外键。
        p = Problem(**self.BASE, max_updates_per_commit=1, observation_window=1)
        plan = plan_migration(p)
        self.assertEqual(plan.commit_count, 2)
        mid = plan.snapshots[1]
        self.assertEqual(mid.readable_aliases, {1: "A"})
        self.assertEqual(resolve(mid, mid.fk_values["fk"]), "A")

    def test_deferred_fk_tolerates_dangling_intermediate(self):
        # 事务尾校验：中间快照允许外键悬空，最终快照必须就位。
        p = Problem(
            rows=(Row("A", 1, 2), Row("C", 5, 5)),
            foreign_keys=(ForeignKey("fk", "C", "A", deferred=True),),
            max_updates_per_commit=1,
            observation_window=0,
        )
        plan = plan_migration(p)
        self.assertEqual(plan.commit_count, 2)
        mid = plan.snapshots[1]
        self.assertIsNone(resolve(mid, mid.fk_values["fk"]))
        self.assertEqual(plan.snapshots[-1].fk_values["fk"], 2)


class TestObservationWindow(unittest.TestCase):
    def test_window_blocks_key_reuse_until_expiry(self):
        # W=2：B 让出键 2 后，A 须等待一个空提交才能复用。
        p = Problem(
            rows=(Row("A", 1, 2), Row("B", 2, 3)),
            max_updates_per_commit=1,
            observation_window=2,
        )
        plan = plan_migration(p)
        self.assertEqual(plan.commit_count, 3)
        s1, s2 = plan.snapshots[1], plan.snapshots[2]
        self.assertEqual(s1.readable_aliases, {2: "B"})
        self.assertNotIn(2, s1.writable_keys)   # 别名剩余寿命 2，不可写
        self.assertEqual(s2.readable_aliases, {2: "B"})
        self.assertIn(2, s2.writable_keys)      # 剩余寿命 1，下一提交可复用
        # 中间是一次空提交（等待别名过期）。
        self.assertEqual(len(plan.commits[1].moves), 0)
        self.assertEqual(len(plan.commits[1].fk_updates), 0)


class TestStaticConflicts(unittest.TestCase):
    def test_duplicate_target_keys(self):
        p = Problem(rows=(Row("A", 1, 3), Row("B", 2, 3)))
        with self.assertRaises(InfeasibleError) as ctx:
            plan_migration(p)
        self.assertTrue(any("目标主键" in c for c in ctx.exception.conflicts))

    def test_duplicate_initial_keys(self):
        p = Problem(rows=(Row("A", 1, 1), Row("B", 1, 2)))
        with self.assertRaises(InfeasibleError):
            plan_migration(p)

    def test_unique_column_conflict(self):
        p = Problem(
            rows=(
                Row("A", 1, 1, attrs=(("email", "x"),)),
                Row("B", 2, 2, attrs=(("email", "x"),)),
            ),
            unique_columns=("email",),
        )
        with self.assertRaises(InfeasibleError) as ctx:
            plan_migration(p)
        self.assertTrue(any("email" in c for c in ctx.exception.conflicts))

    def test_dangling_foreign_key_definition(self):
        p = Problem(
            rows=(Row("A", 1, 2),),
            foreign_keys=(ForeignKey("fk", "A", "ZZZ"),),
        )
        with self.assertRaises(InfeasibleError):
            plan_migration(p)


class TestNoopAndReplay(unittest.TestCase):
    def test_noop_problem_needs_zero_commits(self):
        p = Problem(
            rows=(Row("A", 1, 1),),
            foreign_keys=(ForeignKey("fk", "A", "A"),),
        )
        plan = plan_migration(p)
        self.assertEqual(plan.commit_count, 0)
        self.assertEqual(len(plan.snapshots), 1)

    def test_replay_rejects_tampered_plan(self):
        p = Problem(
            rows=(Row("A", 1, 2), Row("B", 2, 1)),
            temp_keys=(9,),
            max_updates_per_commit=2,
            observation_window=1,
        )
        # B->1 在第一次提交时违反唯一约束（1 仍被 A 占用）。
        bad = (Commit(index=1, moves=(Move("B", 2, 1),)),)
        with self.assertRaises(ReplayError):
            replay(p, bad)

    def test_replay_rejects_unfinished_plan(self):
        p = Problem(
            rows=(Row("A", 1, 2), Row("B", 2, 1)),
            temp_keys=(9,),
            max_updates_per_commit=2,
            observation_window=1,
        )
        plan = plan_migration(p)
        # 截掉最后一次提交：回放应报告未达到目标状态。
        with self.assertRaises(ReplayError):
            replay(p, plan.commits[:-1])

    def test_replay_accepts_planner_output(self):
        p = Problem(
            rows=(Row("A", 1, 2), Row("B", 2, 1)),
            temp_keys=(9,),
            max_updates_per_commit=2,
            observation_window=1,
        )
        plan = plan_migration(p)
        snaps = replay(p, plan.commits)
        self.assertEqual(len(snaps), 4)
        self.assertEqual(snaps[-1].keys, {"A": 2, "B": 1})


if __name__ == "__main__":
    unittest.main()
