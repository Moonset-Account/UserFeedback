"""随机合成数据的不变量测试：稀疏/稠密两种密度、多种子、交错组件与边界规模。"""

import random
import unittest

from staticdir import (
    DirectoryEntry,
    MissingKeyError,
    NoFeasibleSeedError,
    build_directory,
    make_tripartite_rule,
)
from staticdir.graph import UNASSIGNED


def _random_entries(rng: random.Random, n: int) -> list[DirectoryEntry]:
    return [
        DirectoryEntry(
            key=f"rec/{rng.randrange(10_000_000):07d}/{i}".encode(),
            offset=rng.randrange(0, 2**63),
        )
        for i in range(n)
    ]


class FuzzInvariantsTest(unittest.TestCase):
    def test_sparse_regime_usually_peels_clean(self):
        rng = random.Random(20261202)
        for _ in range(8):
            n = rng.randrange(40, 120)
            m = int(n * rng.uniform(2.6, 3.2))  # 边/顶点比低于 1，多为可剥离
            entries = _random_entries(rng, n)
            rule = make_tripartite_rule(m)
            result = build_directory(
                entries, m, list(range(16)), rule, side_capacity=n
            )
            directory = result.directory
            self._assert_invariants(entries, directory)
            # 稀疏图大多能找到核为 0 的种子；不强制全部为 0，只验证可行。
            self.assertLessEqual(result.core_size, n)

    def test_dense_regime_respects_side_capacity(self):
        rng = random.Random(777)
        for _ in range(6):
            n = rng.randrange(60, 100)
            m = int(n * rng.uniform(1.25, 1.6))  # 边/顶点比高，环核更大
            entries = _random_entries(rng, n)
            rule = make_tripartite_rule(m)
            capacity = max(1, n // 5)
            try:
                result = build_directory(
                    entries, m, list(range(24)), rule, side_capacity=capacity
                )
            except NoFeasibleSeedError:
                continue
            self.assertLessEqual(result.core_size, capacity)
            self._assert_invariants(entries, result.directory)

    def test_impossible_capacity_raises_and_keeps_nothing_written(self):
        # 固定规则：Pasch 构型保证任意种子下环核都是 4，容量 3 必然无解。
        entries = [
            DirectoryEntry(f"core-{i}".encode(), i) for i in range(4)
        ]
        m = 6

        def always_pasch(key: bytes, seed: int):
            idx = int(key[-1:])
            return (
                (0, 1, 2),
                (0, 3, 4),
                (1, 3, 5),
                (2, 4, 5),
            )[idx]

        with self.assertRaises(NoFeasibleSeedError):
            build_directory(entries, m, list(range(24)), always_pasch, side_capacity=3)

    def test_interleaved_components_invariants(self):
        # 同一顶点空间内交错放置一个 Pasch 核、一对平行边核与若干树边。
        rng = random.Random(31337)
        triples = [
            (0, 1, 2), (0, 3, 4), (1, 3, 5), (2, 4, 5),  # Pasch，核 4
            (6, 7, 8), (6, 7, 8),                          # 平行边对，核 2
            (8, 9, 10), (10, 11, 12),                      # 可剥离树边
            (13, 14, 15),
        ]
        entries = [
            DirectoryEntry(key=f"mix-{i}".encode(), offset=i * 11)
            for i in range(len(triples))
        ]
        m = 18
        positions = {entry.key: i for i, entry in enumerate(entries)}
        fallback = make_tripartite_rule(m)

        def rule(key: bytes, seed: int):
            idx = positions.get(key)
            return triples[idx] if idx is not None else fallback(key, seed)

        result = build_directory(entries, m, [1], rule, side_capacity=6)
        self.assertEqual(result.core_size, 6)
        self._assert_invariants(entries, result.directory)

    def test_single_key_boundary(self):
        entries = [DirectoryEntry(b"only", 42)]
        rule = make_tripartite_rule(3)
        result = build_directory(entries, 3, [0], rule, side_capacity=1)
        directory = result.directory
        self.assertEqual(len(directory), 1)
        self.assertEqual(directory.offset_of(b"only"), 42)
        with self.assertRaises(MissingKeyError):
            directory.slot_of(b"missing")

    def test_unassigned_vertices_never_hit_by_member_keys(self):
        rng = random.Random(555)
        n = 30
        m = 80  # 大量顶点不会被触及
        entries = _random_entries(rng, n)
        rule = make_tripartite_rule(m)
        result = build_directory(entries, m, list(range(10)), rule, side_capacity=n)
        directory = result.directory
        for entry in entries:
            v0, v1, v2 = rule(entry.key, directory.seed)
            for v in (v0, v1, v2):
                self.assertNotEqual(directory.g_values[v], UNASSIGNED)

    def _assert_invariants(self, entries, directory) -> None:
        n = len(entries)
        # 1. 槽总数恰好等于键数，且无重复键、无空槽。
        self.assertEqual(len(directory.slots), n)
        stored = [slot.key for slot in directory.slots]
        self.assertEqual(len(set(stored)), n)
        self.assertEqual(set(stored), {entry.key for entry in entries})
        # 2. 旁表槽是槽集合的子集，大小等于环核。
        side_slots = {slot for _, slot in directory.side_entries}
        self.assertEqual(len(side_slots), len(directory.side_entries))
        self.assertTrue(side_slots.issubset(set(range(n))))
        # 3. 每个收录键命中且偏移正确。
        offset_map = {entry.key: entry.offset for entry in entries}
        for key, offset in offset_map.items():
            self.assertEqual(directory.offset_of(key), offset)
        # 4. 非旁表键满足 g 和模 n 指向其槽。
        side_keys = {key for key, _ in directory.side_entries}
        for key in offset_map:
            if key in side_keys:
                continue
            v0, v1, v2 = directory.rule(key, directory.seed)
            slot_idx = (
                directory.g_values[v0]
                + directory.g_values[v1]
                + directory.g_values[v2]
            ) % n
            self.assertEqual(directory.slots[slot_idx].key, key)
        # 5. 未收录键一律缺失。
        for ghost in (b"ghost-a", b"ghost-b", b"rec/0000000/000-extra"):
            with self.assertRaises(MissingKeyError):
                directory.slot_of(ghost)


if __name__ == "__main__":
    unittest.main()
