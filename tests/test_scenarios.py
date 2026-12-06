"""End-to-end scenarios on synthetic data.

Every scenario runs the same batch at several memory budgets and asserts the
plan, apply order and affected-row count are identical, while the staging
statistics show that the tiny budgets really did spill to disk.
"""

import unittest
from decimal import Decimal

import relengine as R


IDS = [f"p{index:03d}" for index in range(24)]


def catalog_table():
    """24 products with a tier column plus a many-to-one join target column."""
    table = R.Table("catalog", ["tier"])
    tiers = [4, 1, 9, 1, 12, 3, 7, 3, 15, 2, 9, 2,
             6, 4, 11, 1, 14, 3, 8, 1, 10, 2, 13, 5]
    for row_id, tier in zip(IDS, tiers):
        # several readers share one target row -> duplicate-target writes
        target = IDS[(IDS.index(row_id) * 7 + 5) % 6]
        table.insert(row_id, {"tier": tier, "markup": (len(row_id) + tier) % 5,
                              "target": target, "src": row_id})
    return table


class EndToEnd(unittest.TestCase):
    def test_many_to_one_join_is_budget_independent(self):
        reference = None
        for budget in (2, 3, 5, 16, 256):
            table = catalog_table()
            result = self._run(table, budget)
            key = (result.access, result.plan, result.affected, result.matched,
                   result.merged_sources, table.values())
            if reference is None:
                reference = key
            else:
                self.assertEqual(key, reference, f"budget {budget} diverged")
            self.assertEqual(result.affected, len(result.updated))
            self.assertLessEqual(result.affected, result.matched)
        self.assertEqual(reference[0][0], "p005")  # lowest qualifying tier read first
        self.assertGreater(reference[2], 0)

    def test_tiny_budget_spills_and_matches_a_large_one(self):
        spilled = catalog_table()
        space = R.SpillSpace()
        try:
            small = self._run(spilled, 2, space=space)
            self.assertGreater(space.file_count(), 1)
            self.assertGreater(small.stats["cursor"].segments, 1)
            self.assertLessEqual(small.stats["contributions"].peak_in_memory, 2)
        finally:
            space.close()
        resident = catalog_table()
        large = self._run(resident, 10_000)
        self.assertEqual(
            (small.access, small.plan, small.affected, small.updated, spilled.values()),
            (large.access, large.plan, large.affected, large.updated, resident.values()),
        )

    def _run(self, table, budget, space=None):
        def join(row):
            # every reader of a shared target derives the same value from the
            # target's own tier, so these merge into one write
            agreed = table.value(row["target"], "tier") + 2
            return [R.JoinContribution(row["target"], agreed, "join:" + row["src"])]

        return R.run_batch_update(
            table, index_column="tier", predicate=lambda row: row["tier"] >= 3,
            join=join, space=space, budget=budget,
        )


class MergeAndConflictScenarios(unittest.TestCase):
    def test_two_readers_agree_and_a_third_disagrees(self):
        table = R.Table("catalog", ["tier"])
        table.insert("r1", {"tier": 4})
        table.insert("r2", {"tier": 5})
        table.insert("r3", {"tier": 6})
        with self.assertRaises(R.UpdateConflict) as caught:
            def join(row):
                value = 11 if row["tier"] == 6 else 9
                return [R.JoinContribution("r1", value, "join:tier" + str(row["tier"]))]

            R.run_batch_update(
                table, index_column="tier", predicate=lambda row: True,
                join=join, budget=2,
            )
        entries = caught.exception.conflicts["r1"]
        self.assertEqual([entry.value for entry in entries], [9, 11])
        self.assertEqual(entries[0].sources, ("join:tier4", "join:tier5"))
        self.assertEqual(entries[1].sources, ("join:tier6",))
        self.assertEqual(table.values(), {
            "r1": {"tier": 4}, "r2": {"tier": 5}, "r3": {"tier": 6},
        })

    def test_decimal_derivations_merge_exactly(self):
        table = R.Table("catalog", ["tier"])
        table.insert("a", {"tier": 10})
        table.insert("b", {"tier": 20})

        def join(row):
            if row["tier"] == 10:
                return [R.JoinContribution("a", Decimal("12.50"), "join:a")]
            return [R.JoinContribution("a", Decimal("25") / Decimal("2"), "join:b")]

        result = R.run_batch_update(
            table, index_column="tier", predicate=lambda row: True,
            join=join, budget=2,
        )
        self.assertEqual(result.plan, (("a", Decimal("12.50")),))
        self.assertEqual(result.affected, 1)  # Decimal("25")/2 == Decimal("12.5")


class ObservableMigration(unittest.TestCase):
    def test_swap_plan_and_final_index_state(self):
        table = R.Table("catalog", ["tier"])
        for row_id, tier in (("a", 1), ("b", 2), ("c", 3)):
            table.insert(row_id, {"tier": tier})
        result = R.run_batch_update(
            table, index_column="tier", predicate=lambda row: True,
            new_value=lambda row: 4 - row["tier"], budget=2,
        )
        self.assertEqual(result.access, ("a", "b", "c"))
        self.assertEqual(result.plan, (("a", 3), ("b", 2), ("c", 1)))
        # b derives 4 - 2 == 2, which is already stored, so it is matched but
        # not counted as affected; the other two rows change
        self.assertEqual(result.matched, 3)
        self.assertEqual(result.updated, ("a", "c"))
        self.assertEqual(result.affected, 2)
        self.assertEqual(table.index_entries("tier"), ((1, "c"), (2, "b"), (3, "a")))

    def test_predicate_reentry_after_update_is_ignored(self):
        table = R.Table("catalog", ["tier"])
        table.insert("reader", {"tier": 5})
        table.insert("target", {"tier": 1})
        reads = []

        def join(row):
            reads.append(row["tier"])
            return [R.JoinContribution("target", 6, "join:reader")]

        result = R.run_batch_update(
            table, index_column="tier", predicate=lambda row: 3 <= row["tier"] <= 7,
            join=join, budget=2,
        )
        self.assertEqual(reads, [5])
        self.assertEqual(result.access, ("reader",))
        self.assertEqual(result.plan, (("target", 6),))
        self.assertEqual(result.affected, 1)
        self.assertEqual(table.value("target", "tier"), 6)  # now recoloured green
        self.assertTrue(3 <= table.value("target", "tier") <= 7)

    def test_generation_invalidation_signature(self):
        """A written row is never read afterwards, so no stale read is possible."""
        table = R.Table("catalog", ["tier"])
        for index in range(10):
            table.insert(f"r{index}", {"tier": index})
        order = []

        def join(row):
            order.append(("read", row["tier"]))
            return [R.JoinContribution(f"r{9 - row['tier']}", row["tier"] + 1,
                                       "join:" + str(row["tier"]))]

        result = R.run_batch_update(
            table, index_column="tier", predicate=lambda row: True,
            join=join, budget=2,
        )
        read_tiers = [tier for _kind, tier in order]
        self.assertEqual(read_tiers, list(range(10)))
        # every target was planned after all reads finished; r5 already holds
        # the value it is assigned, so only nine rows are affected
        self.assertEqual(result.matched, 10)
        self.assertEqual(len(result.updated), 9)
        written_tiers = {tier for _id, tier in result.plan}
        self.assertEqual(written_tiers, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10})
        self.assertEqual(table.index_entries("tier")[0], (1, "r9"))


class LiveCursorContrast(unittest.TestCase):
    @staticmethod
    def live_update(table, column, predicate, new_value):
        writes = []
        position = None
        for _ in range(10000):
            candidate = None
            for key, row_id in table.iter_index_entries(column):
                marker = (R.engine.index_sort_key(key), table.identity_order(row_id))
                if position is not None and marker <= position:
                    continue
                candidate = (marker, row_id)
                break
            if candidate is None:
                return writes
            position, row_id = candidate
            if not predicate(table.snapshot(row_id)):
                continue
            table.write_through(row_id, column, new_value(table.snapshot(row_id)))
            writes.append(row_id)
        raise AssertionError("live cursor did not terminate")

    def test_live_cursor_writes_a_swapped_row_twice(self):
        table = R.Table("catalog", ["tier"])
        table.insert("a", {"tier": 1})
        table.insert("b", {"tier": 2})
        writes = self.live_update(table, "tier", lambda row: True, lambda row: 3 - row["tier"])
        # a flips 1->2, is re-read at its new key and flips back; b is then read
        self.assertEqual(writes, ["a", "a", "b"])
        self.assertEqual(table.values(), {"a": {"tier": 1}, "b": {"tier": 1}})

        snapshot = R.Table("catalog", ["tier"])
        snapshot.insert("a", {"tier": 1})
        snapshot.insert("b", {"tier": 2})
        result = R.run_batch_update(
            snapshot, index_column="tier", predicate=lambda row: True,
            new_value=lambda row: 3 - row["tier"], budget=2,
        )
        self.assertEqual(result.updated, ("a", "b"))
        self.assertEqual(snapshot.values(), {"a": {"tier": 2}, "b": {"tier": 1}})


if __name__ == "__main__":
    unittest.main()
