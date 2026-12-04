"""可互通副本组（双向连通团）与读写条件的单元测试。"""

import unittest

from release_planner import communicable_groups, has_quorum
from release_planner.model import CompatibilityMatrix, ReadWriteRequirement

from tests.helpers import (
    VERSION_MID,
    VERSION_NEW,
    VERSION_OLD,
    full_matrix,
    three_version_trap_matrix,
)


class CommunicableGroupsTest(unittest.TestCase):
    def test_full_compatibility_single_maximal_clique(self):
        state = (VERSION_OLD, VERSION_OLD, VERSION_NEW)
        groups = communicable_groups(
            state, full_matrix((VERSION_OLD, VERSION_NEW)), ReadWriteRequirement()
        )
        self.assertEqual(groups, ((0, 1, 2),))

    def test_directed_single_check_is_not_enough(self):
        # old -> new 允许，但 new -> old 拒绝：两个方向必须同时放行
        matrix = three_version_trap_matrix()
        self.assertTrue(matrix.allows(VERSION_OLD, VERSION_NEW))
        self.assertFalse(matrix.allows(VERSION_NEW, VERSION_OLD))

        state = (VERSION_OLD, VERSION_NEW)
        groups = communicable_groups(state, matrix, ReadWriteRequirement(min_group_size=2))
        self.assertEqual(groups, ())  # 不构成可互通对
        self.assertFalse(has_quorum(state, matrix, ReadWriteRequirement(min_group_size=2)))
        # 放宽到单副本组时，两个极大团都是单点
        singles = communicable_groups(state, matrix, ReadWriteRequirement(min_group_size=1))
        self.assertEqual(singles, ((0,), (1,)))

    def test_three_versions_partial_compatibility_splits_cliques(self):
        matrix = three_version_trap_matrix()
        # r0=old, r1=mid, r2=new：old-mid 互通、mid-new 互通、old-new 不互通
        state = (VERSION_OLD, VERSION_MID, VERSION_NEW)
        groups = communicable_groups(state, matrix, ReadWriteRequirement(min_group_size=2))
        self.assertEqual(groups, ((0, 1), (1, 2)))
        self.assertNotIn((0, 2), groups)
        self.assertNotIn((0, 1, 2), groups)

    def test_offline_replicas_are_excluded(self):
        matrix = full_matrix((VERSION_OLD, VERSION_NEW))
        state = (VERSION_OLD, VERSION_OLD, VERSION_NEW)
        groups = communicable_groups(
            state, matrix, ReadWriteRequirement(min_group_size=2), offline=(0,)
        )
        self.assertEqual(groups, ((1, 2),))
        # 离线后只剩一个副本，规模 2 的读写条件不满足
        self.assertFalse(
            has_quorum(state, matrix, ReadWriteRequirement(min_group_size=3), offline=(0,))
        )

    def test_required_replica_offline_kills_quorum(self):
        matrix = full_matrix((VERSION_OLD,))
        state = (VERSION_OLD, VERSION_OLD, VERSION_OLD)
        req = ReadWriteRequirement(min_group_size=1, required_replicas=frozenset({0}))
        self.assertTrue(has_quorum(state, matrix, req))
        self.assertFalse(has_quorum(state, matrix, req, offline=(0,)))

    def test_required_replica_must_be_inside_every_group(self):
        matrix = three_version_trap_matrix()
        state = (VERSION_OLD, VERSION_MID, VERSION_NEW)
        req = ReadWriteRequirement(min_group_size=2, required_replicas=frozenset({2}))
        groups = communicable_groups(state, matrix, req)
        # 只有 (1, 2) 同时满足规模和必含 r2
        self.assertEqual(groups, ((1, 2),))

    def test_min_group_size_boundary(self):
        matrix = full_matrix((VERSION_OLD,))
        state = (VERSION_OLD, VERSION_OLD)
        self.assertTrue(has_quorum(state, matrix, ReadWriteRequirement(min_group_size=2)))
        self.assertFalse(
            has_quorum(state, matrix, ReadWriteRequirement(min_group_size=2), offline=(0,))
        )

    def test_same_version_communication_is_also_checked(self):
        # 同版本自身通信也可能被矩阵拒绝：不能假设同版本天然互通
        matrix = CompatibilityMatrix({(VERSION_OLD, VERSION_OLD): False})
        state = (VERSION_OLD, VERSION_OLD)
        groups = communicable_groups(state, matrix, ReadWriteRequirement(min_group_size=1))
        self.assertEqual(groups, ((0,), (1,)))
        self.assertFalse(has_quorum(state, matrix, ReadWriteRequirement(min_group_size=2)))

    def test_empty_online_set(self):
        matrix = full_matrix((VERSION_OLD,))
        state = (VERSION_OLD,)
        self.assertEqual(
            communicable_groups(
                state, matrix, ReadWriteRequirement(), offline=(0,)
            ),
            (),
        )


if __name__ == "__main__":
    unittest.main()
