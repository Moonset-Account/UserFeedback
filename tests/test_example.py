"""End-to-end test of the shipped example order."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from cooling_maintenance import replay
from cooling_maintenance.cli import order_from_dict

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "two_groups_shared_standby.json"


class ExampleOrderTests(unittest.TestCase):
    def test_example_is_infeasible_at_cell_two_region_two(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        result = replay(order_from_dict(data))

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 2)
        self.assertEqual(result.failure.region, "r2")
        self.assertEqual(result.failure.cabinet, "cabinet-b")
        # Total supply at cell 2 is M1 1 + M2 1 + S 5 = 7; total demand is
        # 4 (r1) + 6 (r2) = 10, so 3 units are short no matter how S is split.
        self.assertIn("short by 3", result.failure.reason)

    def test_example_cell_zero_and_one_allocations(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        result = replay(order_from_dict(data))

        cell0, cell1 = result.cells[0], result.cells[1]
        self.assertEqual(cell0.percent, {"M1": 100, "M2": 100, "S": 100})
        self.assertEqual(cell0.cabinet, {"cabinet-a": 5, "cabinet-b": 5})
        self.assertEqual(cell0.margin_after, {"cabinet-a": 4, "cabinet-b": 4})

        # Both mains are off at cell 1; the shared standby splits its 5-unit
        # ceiling, refilling cabinet-a's margin and only 1 unit for cabinet-b.
        self.assertEqual(cell1.percent, {"M1": 0, "M2": 0, "S": 100})
        self.assertEqual(cell1.cabinet, {"cabinet-a": 4, "cabinet-b": 1})
        self.assertEqual(cell1.margin_after, {"cabinet-a": 2, "cabinet-b": 0})
        self.assertEqual(
            sum(cell1.unit_to_region.values()),
            min(5, sum(cell1.cabinet.values())),
        )


if __name__ == "__main__":
    unittest.main()
