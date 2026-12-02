"""前缀剪枝搜索的正确性差分测试。

用固定种子生成大量本地合成词典与查询，比较 Trie 前缀搜索
（带整支剪枝 + expanded_prefixes 计数）与不剪枝的全表暴力检索
（直接调用题面 edit_distance）的结果，确保任何被剪枝的分支都不含命中。
"""

import pathlib
import random
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dictionary_index import DictionaryIndex, normalize_key  # noqa: E402

ALPHABET = "abcxyzé"  # 含一个非 ASCII 码点
FIXED_QUERIES = ["", "a", "ca", "ac", "cab", "abc", "xyz", "é", "caabc"]


def random_word(rng: random.Random, max_len: int = 6) -> str:
    length = rng.randint(0, max_len)
    return "".join(rng.choice(ALPHABET) for _ in range(length))


class EmptyIndexTests(unittest.TestCase):
    def test_empty_index_search(self):
        idx = DictionaryIndex()
        self.assertEqual(idx.row_count, 0)
        page = idx.search("ca", 0)
        self.assertEqual(page.row_ids, [])
        self.assertEqual(page.total, 0)
        self.assertEqual(page.total_prefixes, 1)   # 只有根前缀
        self.assertEqual(page.expanded_prefixes, 1)  # 根被展开
        cursor = idx.open_cursor("ca", 3, page_size=5)
        self.assertEqual(cursor.next_page().row_ids, [])
        self.assertTrue(cursor.exhausted)


class PruningEngagesTests(unittest.TestCase):
    def test_impossible_long_branch_is_skipped(self):
        # "ca" cap=1 只接受长度 1..3 的键；z 分支全是长键，应被整支跳过，
        # 展开前缀数明显小于 Trie 前缀总数。
        rows = [(i, "z" * (4 + (i % 4))) for i in range(1, 12)]
        rows += [(900, "ca"), (901, "ac"), (902, "cab")]
        idx = DictionaryIndex(rows)
        total = idx.prefix_count
        result = idx.search("ca", 1)
        self.assertLess(result.expanded_prefixes, total)
        # 剪枝不影响正确命中。
        self.assertEqual(result.row_ids, [900, 901, 902])
        brute = idx.brute_force_search("ca", 1)
        self.assertEqual(result.row_ids, brute.row_ids)


class RandomDifferentialTests(unittest.TestCase):
    def test_prefix_search_matches_brute_force_on_synthetic_data(self):
        rng = random.Random(20261203)
        pruned_runs = 0
        total_runs = 0

        for dataset_idx in range(24):
            n_rows = rng.randint(1, 60)
            ids = rng.sample(range(1, 500), n_rows)
            rows = [(rid, random_word(rng)) for rid in ids]
            # 偶尔注入题面风格的固定词，保证关键交错结构被覆盖。
            if dataset_idx % 3 == 0:
                rows += [(700 + dataset_idx, "CA"), (701 + dataset_idx, "ac"),
                         (702 + dataset_idx, "abc"), (703 + dataset_idx, "cab")]
            idx = DictionaryIndex(rows)

            queries = list(FIXED_QUERIES)
            queries += [random_word(rng, max_len=5) for _ in range(12)]

            for query in queries:
                for cap in range(4):
                    total_runs += 1
                    fast = idx.search(query, cap)
                    oracle = idx.brute_force_search(query, cap)

                    # 1) 行号序列（含全局排序）完全一致。
                    self.assertEqual(
                        fast.row_ids, oracle.row_ids,
                        msg=f"dataset={dataset_idx} query={query!r} cap={cap}",
                    )
                    # 2) 每条命中的距离 / 键 / 行号三元组一致。
                    self.assertEqual(
                        [(m.row_id, m.distance, m.key) for m in fast.matches],
                        [(m.row_id, m.distance, m.key) for m in oracle.matches],
                        msg=f"detail mismatch dataset={dataset_idx} query={query!r} cap={cap}",
                    )
                    # 3) 计数不变量。
                    self.assertGreaterEqual(fast.expanded_prefixes, 1)
                    self.assertLessEqual(fast.expanded_prefixes, fast.total_prefixes)
                    # 4) 同一查询重复执行计数稳定。
                    again = idx.search(query, cap)
                    self.assertEqual(again.expanded_prefixes, fast.expanded_prefixes)
                    self.assertEqual(again.row_ids, fast.row_ids)
                    if fast.expanded_prefixes < fast.total_prefixes:
                        pruned_runs += 1

                    # 5) 游标全量结果与检索一致（快照固定）。
                    cur = idx.open_cursor(query, cap, page_size=rng.randint(1, 5))
                    self.assertEqual(
                        [m.row_id for m in cur.fetch_all()], oracle.row_ids
                    )

        # 固定种子下必然出现大量剪枝运行，证明优化路径被实际执行而非空转。
        self.assertGreater(pruned_runs, 50, msg=f"pruned_runs={pruned_runs}/{total_runs}")
        self.assertGreater(total_runs, 1000)

    def test_pagination_partition_covers_all_matches_randomly(self):
        rng = random.Random(99)
        rows = [(i, random_word(rng, max_len=4)) for i in range(1, 120)]
        idx = DictionaryIndex(rows)
        for query in ["a", "ca", "é", ""]:
            for cap in range(4):
                expected = idx.search(query, cap).row_ids
                page_size = rng.randint(1, 7)
                cursor = idx.open_cursor(query, cap, page_size=page_size)
                collected: list[int] = []
                while not cursor.exhausted:
                    page = cursor.next_page()
                    self.assertLessEqual(len(page.matches), page_size)
                    collected.extend(page.row_ids)
                self.assertEqual(collected, expected)


class NormalizationOrderingPropertyTests(unittest.TestCase):
    def test_case_variants_always_share_key(self):
        rng = random.Random(7)
        words = ["ca", "CA", "Ca", "cA", "ac", "AC", "Ac", "aC"]
        idx = DictionaryIndex([(i + 1, w) for i, w in enumerate(words)])
        for q in words:
            exact = idx.search(q, 0)
            key = normalize_key(q)
            expected_ids = [
                rid for rid, w in enumerate(words, start=1)
                if normalize_key(w) == key
            ]
            self.assertEqual(exact.row_ids, expected_ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
