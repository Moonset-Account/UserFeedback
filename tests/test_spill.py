import json
from decimal import Decimal

import unittest

import relengine as R


class SpillSpaceTests(unittest.TestCase):
    def test_private_directory_is_removed_on_close(self):
        space = R.SpillSpace()
        directory = space.directory
        self.assertTrue(directory.is_dir())
        space.close()
        self.assertFalse(directory.exists())
        self.assertTrue(space.closed)

    def test_segment_paths_are_inside_private_directory(self):
        with R.SpillSpace() as space:
            path = space.segment_path("seg", 0)
            self.assertEqual(path.parent, space.directory)
            self.assertEqual(path.name, "seg-00000000.jsonl")

    def test_closed_space_rejects_new_segments(self):
        space = R.SpillSpace()
        space.close()
        with self.assertRaises(RuntimeError):
            space.segment_path("seg", 1)


class SpillListTests(unittest.TestCase):
    def test_bounded_order_is_preserved(self):
        with R.SpillSpace() as space:
            staged = R.SpillList(space, budget=2, name="list")
            for index in range(7):
                staged.append({"i": index})
            staged.finish()
            self.assertEqual([item["i"] for item in staged], list(range(7)))
            self.assertEqual(staged.stats().peak_in_memory, 2)
            self.assertEqual(staged.stats().segments, 4)

    def test_iteration_before_finish_is_rejected(self):
        with R.SpillSpace() as space:
            staged = R.SpillList(space, budget=2, name="list")
            staged.append("x")
            with self.assertRaises(RuntimeError):
                list(staged)
            staged.finish()
            self.assertEqual(list(staged), ["x"])

    def test_reverse_iteration(self):
        with R.SpillSpace() as space:
            staged = R.SpillList(space, budget=2, name="list")
            for index in range(5):
                staged.append(index)
            staged.finish()
            self.assertEqual(list(staged.iter_reverse()), [4, 3, 2, 1, 0])

    def test_budget_below_two_is_rejected(self):
        with R.SpillSpace() as space:
            with self.assertRaises(ValueError):
                R.SpillList(space, budget=1, name="list")


class SpillSorterTests(unittest.TestCase):
    def test_sorted_merge_with_tiny_budget(self):
        with R.SpillSpace() as space:
            sorter = R.SpillSorter(space, budget=2, name="sort")
            values = [5, 1, 9, 3, 7, 0, 8, 2, 6, 4]
            for value in values:
                sorter.add((value,), value)
            sorter.finish()
            self.assertEqual([payload for _key, payload in sorter], sorted(values))
            self.assertLessEqual(sorter.stats().peak_in_memory, 2)
            self.assertGreater(sorter.stats().segments, 1)

    def test_ties_preserve_insertion_order(self):
        with R.SpillSpace() as space:
            sorter = R.SpillSorter(space, budget=2, name="sort")
            for index in range(6):
                sorter.add((1,), index)
            sorter.finish()
            self.assertEqual([payload for _key, payload in sorter], list(range(6)))

    def test_import_of_runs_stays_bounded(self):
        with R.SpillSpace() as space:
            sorter = R.SpillSorter(space, budget=2, name="sort")
            for value in range(64):
                sorter.add((value,), value)
            sorter.finish()
            self.assertLessEqual(sorter.stats().peak_in_memory, 2)
            self.assertEqual(len(list(sorter)), 64)
            # merging pairwise must collapse runs, not leave them behind
            self.assertLessEqual(space.file_count(), 2)


class SpillCodecTests(unittest.TestCase):
    def test_roundtrip_types(self):
        samples = [
            None,
            True,
            False,
            0,
            -3,
            "text",
            Decimal("1.25"),
            ("a", Decimal("2")),
            [1, "b"],
            {"k": Decimal("-1.5")},
        ]
        with R.SpillSpace() as space:
            staged = R.SpillList(space, budget=2, name="codec")
            for sample in samples:
                staged.append(sample)
            staged.finish()
            restored = list(staged)
        self.assertEqual(restored, samples)
        for original, copy in zip(samples, restored):
            self.assertEqual(type(copy), type(original))

    def test_float_is_rejected(self):
        with R.SpillSpace() as space:
            staged = R.SpillList(space, budget=2, name="codec")
            with self.assertRaises(TypeError):
                staged.append(1.5)
            staged.append(Decimal("1.5"))
            staged.finish()
            self.assertEqual(list(staged), [Decimal("1.5")])

    def test_json_segments_are_plain_text(self):
        with R.SpillSpace() as space:
            staged = R.SpillList(space, budget=2, name="codec")
            staged.append(("x", Decimal("3.5")))
            staged.finish()
            path = space.segment_path("codec-0001", 0)
            with path.open(encoding="utf-8") as handle:
                payload = json.loads(handle.readline())
            self.assertEqual(payload, {"$tuple": ["x", {"$decimal": "3.5"}]})
