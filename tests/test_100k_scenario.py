"""End-to-end recheck on a 100,000-row partition.

The synthetic sequence deliberately mixes:

* sign flips      - ``sub`` records (constant minus current value);
* saturation      - every record clamps to integer bounds;
* reverse moves   - further ``sub`` records applied *after* a saturation;
* mid-run resets  - ``reset`` records that discard the accumulated state.

Assertions are backed by a row-by-row brute-force oracle, and every update
prints exactly which tree nodes had to be recomputed instead of rescanning the
partition.
"""

import math
import random
import unittest

import helpers  # noqa: F401  (sys.path bootstrap for python -I)
from balance import INF, NEG_INF, IntegerInterval, PartitionTree
from helpers import brute_apply, brute_preimage, brute_summary

N = 100_000


def build_scenario(seed=20261201):
    """100k rows covering flip / saturate-then-reverse / reset patterns."""

    rng = random.Random(seed)
    rows = []
    for i in range(N):
        if i and i % 5_000 == 0:
            # Deterministic mid-run resets at regular checkpoints.
            rows.append(
                {
                    "op": "reset",
                    "c": rng.randint(-40, 40),
                    "lo": rng.randint(-50, -10),
                    "hi": rng.randint(10, 50),
                }
            )
            continue
        op = rng.choice(["add", "sub", "sub", "add", "reset"])
        lo = rng.randint(-32, 8)
        hi = rng.randint(max(lo, -8), 32)
        rows.append({"op": op, "c": rng.randint(-40, 40), "lo": lo, "hi": hi})
    return rows


class HundredThousandRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = build_scenario()
        cls.tree = PartitionTree(cls.rows)
        cls.rng = random.Random(777)

    def test_01_root_summary_equals_rowwise_fold(self):
        self.assertEqual(self.tree.size, N)
        self.assertEqual(self.tree.root_summary(), brute_summary(self.rows))
        # The sequence includes every operation kind.
        self.assertIn("sub", {r["op"] for r in self.rows})
        self.assertIn("reset", {r["op"] for r in self.rows})
        self.assertIn("add", {r["op"] for r in self.rows})

    def test_02_random_segments_against_brute_force(self):
        starts = [
            0,
            N - 1,
            5_000 - 3,      # straddles a reset checkpoint
            5_000,
            12_345,
            67_890,
        ]
        starts.extend(self.rng.sample(range(N), 20))
        values = [
            0,
            1,
            -1,
            73,
            -73,
            10**120,       # wider than any machine word
            -(10**120),
        ]
        for start in starts:
            for length in (0, 1, 2, 17, 64):
                end = min(N, start + length)
                for x in values:
                    self.assertEqual(
                        self.tree.apply(x, start, end),
                        brute_apply(self.rows, x, start, end),
                        f"mismatch at [{start},{end}) x={x}",
                    )

    def test_03_reverse_lookup_includes_saturated_tails(self):
        # A window crossing a reset: output becomes constant, so every integer
        # start is legal - tails must be reported, not truncated.
        start, end = 4_998, 5_004
        summary = self.tree.range_summary(start, end)
        self.assertEqual(summary.lo, summary.hi)  # constant image
        iv = self.tree.reverse_lookup(summary.lo, summary.hi, start, end)
        self.assertEqual(iv, IntegerInterval(NEG_INF, INF))

        # Finite-domain reverse lookup matches an exhaustive scan.
        domain = IntegerInterval(-60, 60)
        for _ in range(10):
            s = self.rng.randrange(N - 30)
            e = s + self.rng.randint(1, 30)
            tlo = self.rng.randint(-25, 20)
            thi = tlo + self.rng.randint(0, 15)
            got = self.tree.reverse_lookup(tlo, thi, s, e, domain)
            want = brute_preimage(self.rows, tlo, thi, s, e, domain)
            self.assertEqual(got, want)

    def test_04_update_recomputes_only_the_log_n_path(self):
        depth = int(math.log2(self.tree.capacity))
        new_row = {"op": "sub", "c": 11, "lo": -7, "hi": 7}

        for index in (0, N - 1, 5_000, 42_424, 99_999):
            self.tree.reset_counters()
            leaf, path = self.tree.update(index, new_row)
            self.rows[index] = new_row

            # Exactly depth internal nodes plus the single leaf are recomputed.
            self.assertEqual(len(path), depth)
            self.assertEqual(self.tree.merge_count, depth)
            chain = [leaf] + path
            for child, parent in zip(chain, chain[1:]):
                self.assertEqual(child >> 1, parent)
            print(
                f"\n[100k update] index={index:>6} leaf_node={leaf} "
                f"recomputed_internal_nodes={path} ({len(path)} nodes, "
                f"no rescan of the other {N - 1} records)"
            )

            # Consistency after each update without rebuilding.
            self.assertEqual(self.tree.root_summary(), brute_summary(self.rows))
            s = max(0, index - 20)
            e = min(N, index + 20)
            for x in (-99, 0, 99, 10**80):
                self.assertEqual(
                    self.tree.apply(x, s, e),
                    brute_apply(self.rows, x, s, e),
                )

    def test_05_interleaved_updates_and_queries(self):
        rng = random.Random(31337)
        for round_no in range(20):
            index = rng.randrange(N)
            row = {
                "op": rng.choice(["add", "sub", "reset"]),
                "c": rng.randint(-40, 40),
                "lo": rng.randint(-32, 0),
                "hi": rng.randint(0, 32),
            }
            self.tree.update(index, row)
            self.rows[index] = row

            start = rng.randrange(N - 40)
            end = start + rng.randint(1, 40)
            x = rng.choice([rng.randint(-200, 200), 10**100, -(10**100)])
            self.assertEqual(
                self.tree.apply(x, start, end),
                brute_apply(self.rows, x, start, end),
            )
        self.assertEqual(self.tree.root_summary(), brute_summary(self.rows))


if __name__ == "__main__":
    unittest.main()
