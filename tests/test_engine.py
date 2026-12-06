import pathlib
import tempfile
import unittest
from decimal import Decimal

import relengine as R


def price_table(prices, extra=None):
    table = R.Table("prices", ["price"])
    for index, price in enumerate(prices):
        values = {"price": price}
        if extra and index in extra:
            values.update(extra[index])
        table.insert(f"r{index + 1}", values)
    return table


class CursorSnapshotTests(unittest.TestCase):
    def test_access_order_is_index_order_at_open(self):
        table = price_table([30, 10, 20, 10])
        with R.SpillSpace() as space:
            cursor = R.SnapshotCursor(
                table, "price", lambda row: row["price"] >= 10, space, budget=2
            )
            cursor.open()
            self.assertEqual(cursor.access, ("r2", "r4", "r3", "r1"))
            self.assertEqual(list(cursor.identities()), ["r2", "r4", "r3", "r1"])

    def test_predicate_false_rows_are_absent(self):
        table = price_table([30, 5, 20])
        with R.SpillSpace() as space:
            cursor = R.SnapshotCursor(
                table, "price", lambda row: row["price"] >= 10, space, budget=2
            )
            cursor.open()
            self.assertEqual(cursor.access, ("r3", "r1"))

    def test_cursor_requires_an_secondary_index(self):
        table = R.Table("prices", [])
        table.insert("r1", {"price": 10})
        with self.assertRaises(R.EngineError):
            R.SnapshotCursor(table, "price", lambda row: True, R.SpillSpace(), 2)

    def test_identities_iterate_before_and_after_statistics(self):
        table = price_table([30, 10])
        with R.SpillSpace() as space:
            cursor = R.SnapshotCursor(table, "price", lambda row: True, space, 2)
            cursor.open()
            self.assertEqual(cursor.stats().records, 2)
            self.assertEqual(list(cursor.identities()), ["r2", "r1"])
            # frozen: running the cursor a second time yields the same rows
            self.assertEqual(list(cursor.identities()), ["r2", "r1"])


class IndexKeySwapTests(unittest.TestCase):
    """Updated rows migrate within the index; the frozen plan is unaffected."""

    def test_swapped_keys_are_each_written_exactly_once(self):
        table = price_table([10, 20])
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: row["price"] >= 10,
            new_value=lambda row: 30 - row["price"],
            budget=2,
        )
        self.assertEqual(result.access, ("r1", "r2"))
        self.assertEqual(result.plan, (("r1", 20), ("r2", 10)))
        self.assertEqual(result.updated, ("r1", "r2"))
        self.assertEqual(result.affected, 2)
        self.assertEqual(table.value("r1", "price"), 20)
        self.assertEqual(table.value("r2", "price"), 10)
        # observable: the index keys have traded places
        self.assertEqual(table.index_entries("price"), ((10, "r2"), (20, "r1")))

    def test_growing_keys_migrate_ahead_without_revisit(self):
        table = price_table([10, 20, 30])
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: row["price"] >= 10,
            new_value=lambda row: row["price"] * 2,
            budget=2,
        )
        self.assertEqual(result.access, ("r1", "r2", "r3"))
        self.assertEqual(result.plan, (("r1", 20), ("r2", 40), ("r3", 60)))
        self.assertEqual(result.affected, 3)
        self.assertEqual(table.values(), {
            "r1": {"price": 20}, "r2": {"price": 40}, "r3": {"price": 60},
        })

    def test_shrinking_keys_migrate_behind_without_skip(self):
        table = price_table([10, 20, 30])
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: row["price"] >= 10,
            new_value=lambda row: Decimal(row["price"]) / 2,
            budget=2,
        )
        self.assertEqual(
            result.plan,
            (("r1", Decimal("5")), ("r2", Decimal("10")), ("r3", Decimal("15"))),
        )
        # r1 has fallen out of the predicate range, r2 and r3 remain eligible
        self.assertEqual(result.affected, 3)
        self.assertEqual(table.index_entries("price"), ((5, "r1"), (10, "r2"), (15, "r3")))


class ReentryTests(unittest.TestCase):
    """A target written back into the predicate range must not be rescanned."""

    def test_row_written_into_range_is_not_added_to_base_set(self):
        table = R.Table("prices", ["price"])
        table.insert("a", {"price": 10, "tag": "hot"})
        table.insert("b", {"price": 5, "tag": "cold"})
        seen = []

        def join(row):
            seen.append(row["tag"])
            return [R.JoinContribution("b", 15, "join:a")]

        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: 10 <= row["price"] <= 20,
            join=join,
            budget=2,
        )
        self.assertEqual(seen, ["hot"])  # only the frozen base row was read
        self.assertEqual(result.access, ("a",))
        self.assertEqual(result.plan, (("b", 15),))
        self.assertEqual(result.affected, 1)
        self.assertEqual(table.value("b", "price"), 15)
        self.assertTrue(10 <= table.value("b", "price") <= 20)

    def test_row_leaving_range_still_gets_its_planned_write(self):
        table = R.Table("prices", ["price"])
        table.insert("a", {"price": 10})
        table.insert("b", {"price": 15})
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: 10 <= row["price"] <= 20,
            new_value=lambda row: 40 - row["price"],
            budget=2,
        )
        self.assertEqual(result.access, ("a", "b"))
        self.assertEqual(result.plan, (("a", 30), ("b", 25)))
        self.assertEqual(result.affected, 2)
        self.assertEqual(table.index_entries("price"), ((25, "b"), (30, "a")))


class MergeAndConflictTests(unittest.TestCase):
    def test_duplicate_join_rows_to_one_target_are_merged(self):
        table = price_table([30, 10, 20, 10])
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: row["price"] >= 10,
            join=lambda row: [R.JoinContribution("r3", 99, f"join:{row['price']}")],
            budget=2,
        )
        self.assertEqual(result.plan, (("r3", 99),))
        self.assertEqual(result.updated, ("r3",))
        self.assertEqual(result.matched, 1)
        self.assertEqual(result.affected, 1)
        self.assertEqual(
            result.merged_sources["r3"],
            ("join:10", "join:10", "join:20", "join:30"),
        )
        self.assertEqual(table.value("r3", "price"), 99)
        self.assertEqual(table.value("r1", "price"), 30)
        self.assertEqual(table.value("r2", "price"), 10)
        self.assertEqual(table.value("r4", "price"), 10)

    def test_same_value_from_different_join_rows_merges_even_if_derived_differently(self):
        table = R.Table("orders", ["price"])
        table.insert("a", {"price": 10})
        table.insert("b", {"price": 20})
        table.insert("c", {"price": 30})

        def join(row):
            # a -> 5 computed two different ways; c is written too
            if row["price"] == 10:
                return [
                    R.JoinContribution("a", 5, "join:from-a"),
                    R.JoinContribution("c", 5, "join:from-a"),
                ]
            if row["price"] == 20:
                return [R.JoinContribution("a", 10 - 5, "join:from-b")]
            return []

        result = R.run_batch_update(
            table, index_column="price", predicate=lambda row: True,
            join=join, budget=2,
        )
        self.assertEqual(result.plan, (("a", 5), ("c", 5)))
        self.assertEqual(result.affected, 2)
        self.assertEqual(result.merged_sources["a"], ("join:from-a", "join:from-b"))

    def test_conflicting_values_withdraw_the_whole_statement(self):
        table = price_table([30, 10, 20])
        before = table.values()

        def join(row):
            if row["price"] == 10:
                return [R.JoinContribution("r1", 7, "join:cheap")]
            return [R.JoinContribution("r1", 9, "join:" + str(row["price"]))]

        with self.assertRaises(R.UpdateConflict) as caught:
            R.run_batch_update(
                table,
                index_column="price",
                predicate=lambda row: True,
                join=join,
                budget=2,
            )
        conflict = caught.exception.conflicts["r1"]
        self.assertEqual([entry.value for entry in conflict], [7, 9])
        self.assertIn("join:cheap", str(conflict[0].sources))
        # nothing was written, including targets that were not conflicting
        self.assertEqual(table.values(), before)

    def test_conflict_report_names_every_source_of_each_value(self):
        table = price_table([10, 20])
        with self.assertRaises(R.UpdateConflict) as caught:
            R.run_batch_update(
                table,
                index_column="price",
                predicate=lambda row: True,
                join=lambda row: [
                    R.JoinContribution("r1", 1, "join:low"),
                    R.JoinContribution("r1", 2, "join:" + str(row["price"])),
                    R.JoinContribution("r1", 2, "join:high"),
                ],
                budget=2,
            )
        entries = caught.exception.conflicts["r1"]
        self.assertEqual([entry.value for entry in entries], [1, 2])
        # both base rows propose value 1 through "join:low", so it is listed twice
        self.assertEqual(entries[0].sources, ("join:low", "join:low"))
        self.assertEqual(
            entries[1].sources, ("join:10", "join:high", "join:20", "join:high")
        )

    def test_typed_equality_is_respected(self):
        table = price_table([10])
        with self.assertRaises(R.UpdateConflict) as caught:
            R.run_batch_update(
                table,
                index_column="price",
                predicate=lambda row: True,
                join=lambda row: [
                    R.JoinContribution("r1", True, "join:bool"),
                    R.JoinContribution("r1", 1, "join:int"),
                ],
                budget=2,
            )
        values = [entry.value for entry in caught.exception.conflicts["r1"]]
        self.assertEqual(values, [True, 1])

    def test_numeric_int_and_decimal_merge(self):
        table = price_table([10])
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: True,
            join=lambda row: [
                R.JoinContribution("r1", 5, "join:int"),
                R.JoinContribution("r1", Decimal("5"), "join:decimal"),
            ],
            budget=2,
        )
        self.assertEqual(result.plan, (("r1", 5),))
        self.assertEqual(result.affected, 1)

    def test_unknown_target_is_rejected_before_any_write(self):
        table = price_table([10, 20])
        before = table.values()
        with self.assertRaises(R.UnknownTarget):
            R.run_batch_update(
                table,
                index_column="price",
                predicate=lambda row: True,
                join=lambda row: [R.JoinContribution("nope", 1, "join:bad")],
                budget=2,
            )
        self.assertEqual(table.values(), before)

    def test_unchanged_value_is_not_counted_as_affected(self):
        table = price_table([10])
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: True,
            new_value=lambda row: row["price"],
            budget=2,
        )
        self.assertEqual(result.plan, (("r1", 10),))
        self.assertEqual(result.matched, 1)
        self.assertEqual(result.affected, 0)
        self.assertEqual(result.updated, ())


class OrderingTests(unittest.TestCase):
    def test_plan_order_follows_first_touch_not_identity(self):
        table = price_table([30, 10, 20, 10])
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: row["price"] >= 10,
            new_value=lambda row: row["price"] * 2,
            budget=2,
        )
        self.assertEqual(result.access, ("r2", "r4", "r3", "r1"))
        self.assertEqual(result.plan, (("r2", 20), ("r4", 20), ("r3", 40), ("r1", 60)))
        self.assertEqual(result.updated, ("r2", "r4", "r3", "r1"))

    def test_duplicate_target_is_ordered_by_its_earliest_reader(self):
        table = R.Table("prices", ["price"])
        table.insert("r1", {"price": 20, "reader": "second"})
        table.insert("r2", {"price": 10, "reader": "first"})
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: True,
            join=lambda row: [R.JoinContribution("r1", 5, "join:" + row["reader"])],
            budget=2,
        )
        self.assertEqual(result.access, ("r2", "r1"))
        self.assertEqual(result.plan, (("r1", 5),))
        self.assertEqual(result.merged_sources["r1"], ("join:first", "join:second"))


class BudgetIndependenceTests(unittest.TestCase):
    def _run(self, budget):
        table = R.Table("prices", ["price"])
        keys = [7, 3, 9, 3, 12, 1, 8, 3, 15, 5, 9, 2]
        ids = [f"r{index:02d}" for index in range(len(keys))]
        for index, key in enumerate(keys):
            # every row proposes one write to a distinct target row, so a
            # duplicate target arises only when two readers pick the same one
            table.insert(
                ids[index],
                {
                    "price": key,
                    "weight": (index % 4) + 1,
                    "target": ids[(index * 5 + 3) % len(keys)],
                },
            )
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: row["price"] >= 5,
            join=lambda row: [
                R.JoinContribution(
                    row["target"],
                    row["price"] - row["weight"],
                    "join:" + str(row["price"]),
                )
            ],
            budget=budget,
        )
        return result, table.values()

    def test_plans_match_at_every_budget(self):
        reference = None
        for budget in (2, 3, 4, 8, 64, 512):
            result, values = self._run(budget)
            payload = (
                result.updated,
                result.affected,
                result.matched,
                result.access,
                result.plan,
                result.merged_sources,
                values,
            )
            if reference is None:
                reference = payload
            else:
                self.assertEqual(payload, reference, f"budget={budget} diverged")
            for stats in result.stats.values():
                self.assertLessEqual(stats.peak_in_memory, budget)

    def test_tiny_budget_really_spills_to_disk(self):
        space = R.SpillSpace()
        try:
            table = price_table(list(range(20)))
            result = R.run_batch_update(
                table,
                index_column="price",
                predicate=lambda row: True,
                new_value=lambda row: row["price"] + 1,
                space=space,
                budget=2,
            )
            self.assertGreater(space.file_count(), 1)
            self.assertGreater(result.stats["cursor"].segments, 1)
            self.assertGreater(result.stats["contributions"].segments, 1)
            self.assertLessEqual(result.stats["cursor"].peak_in_memory, 2)
            self.assertLessEqual(result.stats["contributions"].peak_in_memory, 2)
            self.assertEqual(len(result.updated), 20)
        finally:
            space.close()

    def test_caller_supplied_space_survives_and_is_cleaned_by_caller(self):
        space = R.SpillSpace()
        table = price_table(list(range(8)))
        try:
            R.run_batch_update(
                table, index_column="price", predicate=lambda row: True,
                new_value=lambda row: row["price"], space=space, budget=2,
            )
            self.assertTrue(space.directory.is_dir())  # owned by the caller
        finally:
            space.close()
        self.assertFalse(space.directory.exists())

    def test_default_space_is_removed_after_each_batch(self):
        table = price_table(list(range(8)))
        temp_root = pathlib.Path(tempfile.gettempdir())
        before = set(temp_root.glob("relengine-spill-*"))
        R.run_batch_update(
            table, index_column="price", predicate=lambda row: True,
            new_value=lambda row: row["price"], budget=2,
        )
        after = set(temp_root.glob("relengine-spill-*"))
        self.assertEqual(after, before)


class EmptyAndArgumentTests(unittest.TestCase):
    def test_empty_base_set(self):
        table = price_table([1, 2, 3])
        result = R.run_batch_update(
            table,
            index_column="price",
            predicate=lambda row: row["price"] > 100,
            new_value=lambda row: 0,
            budget=2,
        )
        self.assertEqual(result.access, ())
        self.assertEqual(result.plan, ())
        self.assertEqual(result.affected, 0)

    def test_exactly_one_of_new_value_or_join(self):
        table = price_table([10])
        with self.assertRaises(R.EngineError):
            R.run_batch_update(table, index_column="price", predicate=lambda row: True)
        with self.assertRaises(R.EngineError):
            R.run_batch_update(
                table,
                index_column="price",
                predicate=lambda row: True,
                new_value=lambda row: 1,
                join=lambda row: [],
            )

    def test_budget_below_two_is_rejected(self):
        table = price_table([10])
        with self.assertRaises(R.EngineError):
            R.run_batch_update(
                table,
                index_column="price",
                predicate=lambda row: True,
                new_value=lambda row: 1,
                budget=1,
            )

    def test_duplicate_row_identity_is_rejected(self):
        table = price_table([10])
        with self.assertRaises(R.EngineError):
            table.insert("r1", {"price": 20})


class LiveCursorContrastTests(unittest.TestCase):
    """Didactic contrast: a live, re-scanning cursor misbehaves on the same input.

    The helper below is deliberately naive (it re-reads the index after every
    write) and exists only to show what the snapshot cursor prevents on
    synthetic data.
    """

    @staticmethod
    def _live_update(table, column, predicate, new_value):
        writes = []
        written_ids = []
        position = None  # (index key, identity order) of the last read row
        guard = 0
        while True:
            guard += 1
            if guard > 10000:
                raise AssertionError("live cursor did not terminate")
            candidate = None
            for key, row_id in table.iter_index_entries(column):
                marker = (R.engine.index_sort_key(key), table.identity_order(row_id))
                if position is not None and marker <= position:
                    continue
                candidate = (key, row_id)
                break
            if candidate is None:
                break
            key, row_id = candidate
            position = (R.engine.index_sort_key(key), table.identity_order(row_id))
            row = table.snapshot(row_id)
            if not predicate(row):
                continue
            table.write_through(row_id, column, new_value(row))
            writes.append(row_id)
            written_ids.append(row_id)
        return writes

    def test_live_cursor_double_writes_on_key_swap(self):
        table = price_table([10, 20])
        live_writes = self._live_update(
            table, "price", lambda row: row["price"] >= 10, lambda row: 30 - row["price"]
        )
        # r1 -> 20 moves behind r2's key, so the live cursor reaches r1 again
        self.assertEqual(live_writes, ["r1", "r1", "r2"])
        self.assertEqual(table.value("r1", "price"), 10)  # the flip was applied twice
        self.assertEqual(table.value("r2", "price"), 10)

        snapshot_table = price_table([10, 20])
        result = R.run_batch_update(
            snapshot_table,
            index_column="price",
            predicate=lambda row: row["price"] >= 10,
            new_value=lambda row: 30 - row["price"],
            budget=2,
        )
        self.assertEqual(result.updated, ("r1", "r2"))
        self.assertEqual(snapshot_table.values(), {"r1": {"price": 20}, "r2": {"price": 10}})

    def test_live_cursor_cascades_into_newly_qualifying_rows(self):
        live_table = R.Table("prices", ["price"])
        live_table.insert("a", {"price": 10})
        live_table.insert("b", {"price": 5})

        def live_join(table_):
            return lambda row: [R.JoinContribution("b", 15, "join:" + str(row["price"]))]

        # emulate the live loop with immediate join writes
        writes = []
        position = None
        while True:
            candidate = None
            for key, row_id in live_table.iter_index_entries("price"):
                marker = (R.engine.index_sort_key(key), live_table.identity_order(row_id))
                if position is not None and marker <= position:
                    continue
                candidate = row_id
                position = marker
                break
            if candidate is None:
                break
            if not (10 <= live_table.value(candidate, "price") <= 20):
                continue
            for proposal in live_join(live_table)(live_table.snapshot(candidate)):
                live_table.write_through(proposal.target, "price", proposal.value)
                writes.append((candidate, proposal.target, proposal.value))
        self.assertEqual(writes, [("a", "b", 15), ("b", "b", 15)])
        self.assertEqual(live_table.value("a", "price"), 10)
        self.assertEqual(live_table.value("b", "price"), 15)

        snapshot_table = R.Table("prices", ["price"])
        snapshot_table.insert("a", {"price": 10})
        snapshot_table.insert("b", {"price": 5})
        result = R.run_batch_update(
            snapshot_table,
            index_column="price",
            predicate=lambda row: 10 <= row["price"] <= 20,
            join=lambda row: [R.JoinContribution("b", 15, "join:" + str(row["price"]))],
            budget=2,
        )
        self.assertEqual(result.access, ("a",))
        self.assertEqual(result.plan, (("b", 15),))
        self.assertEqual(result.affected, 1)
        self.assertEqual(snapshot_table.values(), {"a": {"price": 10}, "b": {"price": 15}})


if __name__ == "__main__":
    unittest.main()
