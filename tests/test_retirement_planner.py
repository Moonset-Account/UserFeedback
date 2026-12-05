"""Tests for the GF(2) retirement planning module."""

from __future__ import annotations

import json
import random
import tempfile
import unittest
from pathlib import Path
from typing import Any

import retirement_planner as rp


def rich_request() -> rp.RetirementRequest:
    """A small interleaved archive used by the hand-verified scenarios.

    Column 0 is the target.  Rows 0/1 belong to device-A, row 2 to device-B,
    row 3 to device-C, and row 4 is a partner strip that must remain forever.
    """
    matrix = (
        (1, 1, 0),  # strip 0 = x0 XOR x1, device-A
        (0, 0, 1),  # strip 1 = x2,       device-A
        (1, 0, 1),  # strip 2 = x0 XOR x2, device-B
        (0, 1, 0),  # strip 3 = x1,       device-C
        (0, 1, 1),  # strip 4 = x1 XOR x2, permanent partner copy
    )
    devices = (
        rp.DeviceSpec("device-A", 10, (0, 1)),
        rp.DeviceSpec("device-B", 1, (2,)),
        rp.DeviceSpec("device-C", 2, (3,)),
    )
    queries = (
        rp.QuerySpec("query-column-1", (0, 1, 0)),
        rp.QuerySpec("query-column-2", (0, 0, 1)),
    )
    return rp.RetirementRequest(
        matrix=matrix,
        devices=devices,
        queries=queries,
        target_column=0,
        permanent_strips=(4,),
    )


def brute_force_minimum_cost(request: rp.RetirementRequest) -> int | float | None:
    """Independent exhaustive oracle used by randomized cross-checks."""
    row_masks = [rp.vector_to_mask(row) for row in request.matrix]
    query_masks = [rp.vector_to_mask(query.coefficients) for query in request.queries]
    permanent = set(request.permanent_strips)
    target_mask = 1 << request.target_column
    device_count = len(request.devices)
    best: int | float | None = None

    for mask in range(1 << device_count):
        cost: int | float = 0
        removed: set[int] = set()
        for device_index, device in enumerate(request.devices):
            if (mask >> device_index) & 1:
                cost += device.cost
                for strip_index in device.strips:
                    if strip_index not in permanent:
                        removed.add(strip_index)

        remaining = [
            row_masks[index]
            for index in range(len(request.matrix))
            if index not in removed
        ]
        basis = rp.GF2Basis(remaining)
        if basis.contains(target_mask):
            continue
        if any(not basis.contains(query_mask) for query_mask in query_masks):
            continue
        if best is None or cost < best:
            best = cost
    return best


def assert_plan_is_valid(testcase: unittest.TestCase, request: rp.RetirementRequest, plan: rp.RetirementPlan) -> None:
    """Re-check every public proof attachment directly from the request."""
    testcase.assertEqual(plan.status, "optimal")
    testcase.assertTrue(plan.counterexample.strips_identical)
    testcase.assertTrue(plan.counterexample.target_differs)

    device_by_id = {device.id: device for device in request.devices}
    destroyed_devices = [device_by_id[device_id] for device_id in plan.destroyed_device_ids]
    testcase.assertEqual(
        plan.total_cost,
        sum(device.cost for device in destroyed_devices),
    )

    permanent = set(request.permanent_strips)
    removed_rows: set[int] = set()
    for device in destroyed_devices:
        for strip_index in device.strips:
            if strip_index not in permanent:
                removed_rows.add(strip_index)

    expected_remaining = tuple(
        index for index in range(len(request.matrix)) if index not in removed_rows
    )
    testcase.assertEqual(plan.remaining_strip_indices, expected_remaining)

    expected_labels = tuple(
        request.strip_ids[index]
        if request.strip_ids is not None
        else f"strip-{index}"
        for index in expected_remaining
    )
    testcase.assertEqual(plan.remaining_strip_ids, expected_labels)

    remaining_rows = [rp.vector_to_mask(request.matrix[index]) for index in expected_remaining]
    basis = rp.GF2Basis(remaining_rows)
    target_mask = 1 << request.target_column
    testcase.assertFalse(
        basis.contains(target_mask),
        "target must not be in the retained row span",
    )

    testcase.assertEqual(len(plan.query_reconstructions), len(request.queries))
    for query, reconstruction in zip(request.queries, plan.query_reconstructions):
        query_mask = rp.vector_to_mask(query.coefficients)
        testcase.assertEqual(reconstruction.query_id, query.id)
        testcase.assertEqual(reconstruction.coefficient_strip_indices, expected_remaining)
        testcase.assertEqual(reconstruction.coefficient_strip_ids, expected_labels)
        testcase.assertEqual(len(reconstruction.coefficients), len(expected_remaining))

        coefficients = list(reconstruction.coefficients)
        testcase.assertEqual(
            coefficients,
            rp.solve_row_combination(remaining_rows, query_mask),
        )
        reconstructed_mask = 0
        for coefficient, row in zip(coefficients, remaining_rows):
            if coefficient:
                reconstructed_mask ^= row
        testcase.assertEqual(reconstructed_mask, query_mask)
        testcase.assertTrue(reconstruction.vector_verified)
        testcase.assertTrue(reconstruction.sample_evaluation["matches_counterexample"])

    counterexample = plan.counterexample
    sample_a_mask = rp.vector_to_mask(counterexample.sample_a)
    sample_b_mask = rp.vector_to_mask(counterexample.sample_b)
    testcase.assertNotEqual(
        counterexample.sample_a[request.target_column],
        counterexample.sample_b[request.target_column],
    )
    for position, strip_index in enumerate(expected_remaining):
        row = rp.vector_to_mask(request.matrix[strip_index])
        value_a = rp.gf2_dot(row, sample_a_mask)
        value_b = rp.gf2_dot(row, sample_b_mask)
        testcase.assertEqual(value_a, counterexample.strip_values_a[position])
        testcase.assertEqual(value_b, counterexample.strip_values_b[position])
        testcase.assertEqual(
            counterexample.strip_values_a[position],
            counterexample.strip_values_b[position],
        )


class HandVerifiedScenarioTests(unittest.TestCase):
    def test_interleaved_optimal_plan_and_proof(self) -> None:
        request = rich_request()
        plan = rp.plan_retirement(request)

        assert_plan_is_valid(self, request, plan)
        self.assertEqual(plan.destroyed_device_ids, ("device-A", "device-B"))
        self.assertEqual(plan.total_cost, 11)
        self.assertEqual(plan.remaining_strip_indices, (3, 4))
        self.assertEqual(plan.remaining_strip_ids, ("strip-3", "strip-4"))

        first_query, second_query = plan.query_reconstructions
        self.assertEqual(first_query.coefficients, (1, 0))
        self.assertEqual(first_query.expression, "strip-3")
        self.assertEqual(second_query.coefficients, (1, 1))
        self.assertEqual(second_query.expression, "strip-3 ⊕ strip-4")
        self.assertTrue(first_query.sample_evaluation["matches_counterexample"])
        self.assertTrue(second_query.sample_evaluation["matches_counterexample"])

        counterexample = plan.counterexample
        self.assertEqual(counterexample.difference_vector, (1, 0, 0))
        self.assertEqual(counterexample.sample_a, (1, 1, 1))
        self.assertEqual(counterexample.sample_b, (0, 1, 1))
        self.assertEqual((counterexample.target_value_a, counterexample.target_value_b), (1, 0))
        self.assertEqual(counterexample.strip_values_a, (1, 0))
        self.assertEqual(counterexample.strip_values_b, (1, 0))

        # The independent exhaustive search reaches the same optimum.
        exhaustive_plan = rp.plan_retirement(request, method="exhaustive")
        assert_plan_is_valid(self, request, exhaustive_plan)
        self.assertEqual(exhaustive_plan.total_cost, 11)
        self.assertEqual(exhaustive_plan.destroyed_device_ids, ("device-A", "device-B"))
        self.assertGreater(exhaustive_plan.search_nodes, 0)

    def test_json_output_is_serializable(self) -> None:
        plan = rp.plan_retirement(rich_request())
        encoded = plan.to_json()
        decoded = json.loads(encoded)
        self.assertEqual(decoded["status"], "optimal")
        self.assertEqual(decoded["total_cost"], 11)
        self.assertEqual(decoded["counterexample"]["strips_identical"], True)


class BoundaryAndImpossibilityTests(unittest.TestCase):
    def test_empty_destruction_is_optimal_when_target_absent(self) -> None:
        request = rp.RetirementRequest(
            matrix=((0, 1),),
            devices=(rp.DeviceSpec("only-device", 5, (0,)),),
            queries=(rp.QuerySpec("column-1", (0, 1)),),
            target_column=0,
        )
        plan = rp.plan_retirement(request)
        assert_plan_is_valid(self, request, plan)
        self.assertEqual(plan.destroyed_device_ids, ())
        self.assertEqual(plan.total_cost, 0)
        self.assertEqual(plan.remaining_strip_indices, (0,))
        self.assertEqual(plan.query_reconstructions[0].coefficients, (1,))
        self.assertEqual(plan.counterexample.sample_a, (1, 1))
        self.assertEqual(plan.counterexample.sample_b, (0, 1))
        self.assertEqual(plan.counterexample.strip_values_a, (1,))
        self.assertEqual(plan.counterexample.strip_values_b, (1,))

    def test_permanent_strip_exposing_target_is_impossible(self) -> None:
        request = rp.RetirementRequest(
            matrix=((1, 0), (0, 1)),
            devices=(rp.DeviceSpec("device-C", 1, (1,)),),
            queries=(rp.QuerySpec("column-1", (0, 1)),),
            target_column=0,
            permanent_strips=(0,),
        )
        with self.assertRaises(rp.NoFeasiblePlan):
            rp.plan_retirement(request)
        with self.assertRaises(rp.NoFeasiblePlan):
            rp.plan_retirement(request, method="exhaustive")

    def test_query_equal_to_target_forces_target_reconstruction(self) -> None:
        request = rp.RetirementRequest(
            matrix=((1, 0),),
            devices=(rp.DeviceSpec("target-device", 1, (0,)),),
            queries=(rp.QuerySpec("target-query", (1, 0)),),
            target_column=0,
        )
        with self.assertRaises(rp.NoFeasiblePlan):
            rp.plan_retirement(request)

    def test_whole_device_group_lock_makes_plan_impossible(self) -> None:
        # The only query needs strip 1, but the same indivisible device also
        # holds the direct target strip 0.
        request = rp.RetirementRequest(
            matrix=((1, 0), (0, 1)),
            devices=(rp.DeviceSpec("combined-device", 1, (0, 1)),),
            queries=(rp.QuerySpec("account-column", (0, 1)),),
            target_column=0,
        )
        with self.assertRaises(rp.NoFeasiblePlan):
            rp.plan_retirement(request)

    def test_permanent_strip_overlapping_destroyed_device_stays_available(self) -> None:
        request = rp.RetirementRequest(
            matrix=((0, 1), (1, 0)),
            devices=(rp.DeviceSpec("mixed-device", 2, (0, 1)),),
            queries=(rp.QuerySpec("account-column", (0, 1)),),
            target_column=0,
            permanent_strips=(0,),
        )
        plan = rp.plan_retirement(request)
        assert_plan_is_valid(self, request, plan)
        self.assertEqual(plan.destroyed_device_ids, ("mixed-device",))
        self.assertEqual(plan.total_cost, 2)
        self.assertEqual(plan.remaining_strip_indices, (0,))
        self.assertEqual(plan.query_reconstructions[0].coefficients, (1,))
        self.assertEqual(plan.counterexample.difference_vector, (1, 0))

    def test_zero_cost_devices_are_accepted(self) -> None:
        request = rp.RetirementRequest(
            matrix=((1, 1), (0, 1)),
            devices=(
                rp.DeviceSpec("cheap-target", 0, (0,)),
                rp.DeviceSpec("account", 0, (1,)),
            ),
            queries=(rp.QuerySpec("column-1", (0, 1)),),
            target_column=0,
        )
        plan = rp.plan_retirement(request)
        assert_plan_is_valid(self, request, plan)
        # Destroying the target-bearing device costs zero and is optimal.
        self.assertEqual(plan.total_cost, 0)
        self.assertEqual(plan.destroyed_device_ids, ("cheap-target",))
        self.assertEqual(plan.remaining_strip_indices, (1,))


class InputValidationTests(unittest.TestCase):
    def test_ragged_matrix_rejected(self) -> None:
        with self.assertRaises(rp.InvalidRetirementInput):
            rp.request_from_dict({"matrix": [[1, 0], [1]], "devices": [], "queries": [], "target_column": 0})

    def test_target_out_of_range_rejected(self) -> None:
        request = rp.RetirementRequest(
            matrix=((1, 0),),
            devices=(),
            queries=(),
            target_column=2,
        )
        with self.assertRaises(rp.InvalidRetirementInput):
            rp.plan_retirement(request)

    def test_overlapping_device_groups_rejected(self) -> None:
        request = rp.RetirementRequest(
            matrix=((1, 0), (0, 1)),
            devices=(
                rp.DeviceSpec("a", 1, (0, 1)),
                rp.DeviceSpec("b", 1, (1,)),
            ),
            queries=(),
            target_column=0,
        )
        with self.assertRaises(rp.InvalidRetirementInput):
            rp.plan_retirement(request)

    def test_negative_cost_rejected(self) -> None:
        with self.assertRaises(rp.InvalidRetirementInput):
            rp.request_from_dict(
                {
                    "matrix": [[1, 0]],
                    "devices": [{"id": "a", "cost": -1, "strips": [0]}],
                    "queries": [],
                    "target_column": 0,
                }
            )

    def test_query_width_mismatch_rejected(self) -> None:
        with self.assertRaises(rp.InvalidRetirementInput):
            rp.request_from_dict(
                {
                    "matrix": [[1, 0]],
                    "devices": [],
                    "queries": [{"id": "q", "coefficients": [1, 1, 0]}],
                    "target_column": 0,
                }
            )

    def test_dictionary_form_with_string_strip_ids(self) -> None:
        data = {
            "matrix": [[0, 1], [1, 0]],
            "strip_ids": ["account-strip", "target-strip"],
            "devices": [{"id": "device", "cost": 3, "strips": ["target-strip"]}],
            "queries": [{"id": "q", "coefficients": [0, 1]}],
            "target_column": 0,
            "permanent_strips": ["account-strip"],
        }
        plan = rp.plan_retirement(data)
        assert_plan_is_valid(self, rp.request_from_dict(data), plan)
        self.assertEqual(plan.remaining_strip_ids, ("account-strip",))
        self.assertEqual(plan.query_reconstructions[0].coefficient_strip_ids, ("account-strip",))

    def test_separate_cost_and_strip_group_mappings(self) -> None:
        data = {
            "matrix": [
                [1, 1, 0],
                [0, 0, 1],
                [1, 0, 1],
                [0, 1, 0],
                [0, 1, 1],
            ],
            "device_costs": {"device-A": 10.0, "device-B": 1, "device-C": 2},
            "device_strips": {
                "device-A": [0, 1],
                "device-B": [2],
                "device-C": [3],
            },
            "queries": [
                {"id": "q1", "coefficients": [0, 1, 0]},
                {"id": "q2", "coefficients": [0, 0, 1]},
            ],
            "target_column": 0,
            "permanent_strips": [4],
        }
        plan = rp.plan_retirement(data)
        assert_plan_is_valid(self, rp.request_from_dict(data), plan)
        self.assertEqual(plan.total_cost, 11)
        self.assertIsInstance(plan.total_cost, int)
        self.assertEqual(plan.destroyed_device_ids, ("device-A", "device-B"))


class RandomizedOracleTests(unittest.TestCase):
    def test_branch_bound_matches_independent_exhaustive_oracle(self) -> None:
        for seed in range(180):
            with self.subTest(seed=seed):
                request = make_random_request(seed)
                expected_cost = brute_force_minimum_cost(request)

                try:
                    plan = rp.plan_retirement(request, method="branch_bound")
                except rp.NoFeasiblePlan:
                    self.assertIsNone(
                        expected_cost,
                        f"seed {seed}: planner reported infeasible but oracle found cost {expected_cost}",
                    )
                    with self.assertRaises(rp.NoFeasiblePlan):
                        rp.plan_retirement(request, method="exhaustive")
                    continue

                self.assertIsNotNone(expected_cost, f"seed {seed}: oracle found no plan")
                self.assertEqual(plan.total_cost, expected_cost, f"seed {seed} cost mismatch")
                assert_plan_is_valid(self, request, plan)

                exhaustive = rp.plan_retirement(request, method="exhaustive")
                self.assertEqual(exhaustive.total_cost, expected_cost, f"seed {seed} exhaustive mismatch")
                assert_plan_is_valid(self, request, exhaustive)


class CliTests(unittest.TestCase):
    def test_cli_reads_json_and_writes_plan(self) -> None:
        request = rich_request()
        spec = {
            "matrix": [list(row) for row in request.matrix],
            "devices": [
                {"id": device.id, "cost": device.cost, "strips": list(device.strips)}
                for device in request.devices
            ],
            "queries": [
                {"id": query.id, "coefficients": list(query.coefficients)}
                for query in request.queries
            ],
            "target_column": request.target_column,
            "permanent_strips": list(request.permanent_strips),
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            input_path = directory / "spec.json"
            output_path = directory / "plan.json"
            input_path.write_text(json.dumps(spec), encoding="utf-8")

            return_code = rp.main([str(input_path), "--output", str(output_path)])
            self.assertEqual(return_code, 0)

            written = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(written["total_cost"], 11)
            self.assertEqual(written["destroyed_device_ids"], ["device-A", "device-B"])
            self.assertEqual(len(written["query_reconstructions"]), 2)
            self.assertTrue(written["counterexample"]["strips_identical"])

    def test_cli_invalid_input_returns_error_code(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "bad.json"
            input_path.write_text('{"matrix": []}', encoding="utf-8")
            self.assertEqual(rp.main([str(input_path)]), 1)


def make_random_request(seed: int) -> rp.RetirementRequest:
    """Generate a deterministic disjoint-device synthetic instance."""
    rng = random.Random(seed)
    n_columns = rng.randint(1, 4)
    strip_count = rng.randint(1, 7)
    matrix = tuple(
        tuple(rng.randint(0, 1) for _ in range(n_columns))
        for _ in range(strip_count)
    )

    shuffled_rows = list(range(strip_count))
    rng.shuffle(shuffled_rows)
    device_count = rng.randint(1, min(4, strip_count))
    cuts = sorted(rng.sample(range(1, strip_count), device_count - 1)) if device_count > 1 else []
    boundaries = cuts + [strip_count]

    devices: list[rp.DeviceSpec] = []
    start = 0
    for device_index, end in enumerate(boundaries):
        strips = tuple(shuffled_rows[start:end])
        devices.append(
            rp.DeviceSpec(
                id=f"device-{device_index}",
                cost=rng.randint(0, 5),
                strips=strips,
            )
        )
        start = end

    permanent_count = rng.randint(0, min(2, strip_count))
    permanent_strips = tuple(sorted(rng.sample(range(strip_count), permanent_count)))

    query_count = rng.randint(0, 3)
    queries = tuple(
        rp.QuerySpec(
            id=f"query-{index}",
            coefficients=tuple(rng.randint(0, 1) for _ in range(n_columns)),
        )
        for index in range(query_count)
    )
    target_column = rng.randrange(n_columns)
    return rp.RetirementRequest(
        matrix=matrix,
        devices=tuple(devices),
        queries=queries,
        target_column=target_column,
        permanent_strips=permanent_strips,
    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
