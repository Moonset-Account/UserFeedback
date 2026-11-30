"""Seeded property tests: every replay must respect the physical invariants.

These do not assert feasibility (that depends on the random data); they assert
that whenever the engine reports an allocation, the allocation is physically
consistent with the documented policy:

* no unit delivers more than its scaled total ceiling in a cell;
* no unit delivers more than its scaled per-region ceiling to one region;
* the cooling credited to cabinets equals the cooling routed from units;
* margins stay within [0, capacity];
* a reported failure is never accompanied by a later cell.
"""

from __future__ import annotations

import random
import unittest

from cooling_maintenance import Cabinet, CoolingUnit, MaintenanceOrder, Switch, replay


def random_order(rng: random.Random) -> MaintenanceOrder:
    regions = ["r1", "r2"]
    units = [
        CoolingUnit("A", {"r1": rng.randint(0, 6)}, cell_limit=None),
        CoolingUnit("B", {"r1": rng.randint(0, 4), "r2": rng.randint(0, 4)},
                    cell_limit=rng.randint(0, 8)),
        CoolingUnit("C", {"r2": rng.randint(0, 5)}),
    ]
    cabinets = [
        Cabinet("x", "r1", [rng.randint(0, 8) for _ in range(5)],
                initial_margin=rng.randint(0, 4),
                margin_capacity=rng.randint(4, 6)),
        Cabinet("y", "r2", [rng.randint(0, 8) for _ in range(5)],
                initial_margin=rng.randint(0, 4),
                margin_capacity=rng.randint(4, 6)),
    ]
    switches = []
    for uid in ("A", "B", "C"):
        if rng.random() < 0.5:
            switches.append(Switch(uid, rng.randint(0, 4)))
    return MaintenanceOrder(
        units=units,
        regions={"r1": ["A", "B"], "r2": ["B", "C"]},
        cabinets=cabinets,
        switches=switches,
        spin_up=rng.randint(1, 4),
    )


class InvariantTests(unittest.TestCase):
    def test_random_orders_respect_capacity_invariants(self):
        rng = random.Random(20261201)
        feasible_count = 0
        for _ in range(200):
            order = random_order(rng)
            result = replay(order)
            if result.feasible:
                feasible_count += 1
            else:
                self.assertEqual(len(result.cells), result.failure.cell)

            limits = {unit.uid: unit.nominal_cell_limit for unit in order.units}
            caps = {(unit.uid, region): cap
                    for unit in order.units
                    for region, cap in unit.capacity.items()}
            for cell in result.cells:
                per_unit: dict[str, int] = {uid: 0 for uid in limits}
                for (uid, region), qty in cell.unit_to_region.items():
                    self.assertGreaterEqual(qty, 0)
                    self.assertLessEqual(
                        qty, caps[(uid, region)] * cell.percent[uid] // 100,
                        f"per-region ceiling exceeded: {uid}->{region} "
                        f"at cell {cell.cell}",
                    )
                    per_unit[uid] += qty
                for uid, qty in per_unit.items():
                    self.assertLessEqual(
                        qty, limits[uid] * cell.percent[uid] // 100,
                        f"total ceiling exceeded: {uid} at cell {cell.cell}",
                    )
                self.assertEqual(
                    sum(cell.cabinet.values()), sum(cell.unit_to_region.values()),
                    f"cooling not conserved at cell {cell.cell}",
                )
                for cab in order.cabinets:
                    self.assertGreaterEqual(cell.margin_after[cab.cid], 0)
                    self.assertLessEqual(
                        cell.margin_after[cab.cid], cab.effective_margin_capacity
                    )
        # The generator should not be trivially all-feasible or all-infeasible.
        self.assertGreater(feasible_count, 0)
        self.assertLess(feasible_count, 200)

    def test_margin_recurrence_is_exact(self):
        rng = random.Random(7)
        for _ in range(100):
            order = random_order(rng)
            result = replay(order)
            previous = {cab.cid: cab.initial_margin for cab in order.cabinets}
            for cell in result.cells:
                for cab in order.cabinets:
                    self.assertEqual(
                        cell.margin_after[cab.cid],
                        previous[cab.cid] + cell.cabinet[cab.cid] - cab.heat[cell.cell],
                        f"margin recurrence broken for {cab.cid} at cell {cell.cell}",
                    )
                previous = dict(cell.margin_after)

    def test_min_margin_matches_the_trace(self):
        rng = random.Random(99)
        for _ in range(100):
            order = random_order(rng)
            result = replay(order)
            if not result.cells:
                self.assertIsNone(result.min_margin)
                self.assertIsNone(result.min_margin_at)
                continue
            observed = min(
                value
                for cell in result.cells
                for value in cell.margin_after.values()
            )
            self.assertEqual(result.min_margin, observed)
            cid, cell_no = result.min_margin_at
            self.assertEqual(result.cells[cell_no].margin_after[cid], observed)
            # It must be the first cell at which that minimum is reached.
            for cell in result.cells[:cell_no]:
                self.assertTrue(
                    all(value > observed for value in cell.margin_after.values())
                )


if __name__ == "__main__":
    unittest.main()
