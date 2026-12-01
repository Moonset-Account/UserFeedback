import json
import unittest
from fractions import Fraction
from pathlib import Path

from config_preflight import ConfigSpec, SpecError, preflight
from config_preflight.preflight import build_inequalities, extract_unsat_core
from config_preflight.solver import is_feasible

ROOT = Path(__file__).resolve().parents[1]


def normal_release_spec():
    return {
        "version": "release-2026-12-02-normal",
        "switches": ["fast_path"],
        "parameters": {
            "pool_size": {"unit": "thread", "description": "Thread pool size"},
            "backlog_capacity": {"unit": "item", "description": "Queued work capacity"},
            "queue_delay": {"unit": "ms", "description": "Queue wait time"},
        },
        "equations": [
            {"id": "pool-absolute", "target": "pool_size", "offset": {"value": 64, "unit": "thread"}},
            {
                "id": "backlog-rational",
                "target": "backlog_capacity",
                "terms": [{"parameter": "pool_size", "coefficient": "3/2"}],
                "offset": {"value": 5, "unit": "item"},
            },
            {"id": "queue-absolute", "target": "queue_delay", "offset": {"value": 1500, "unit": "ms"}},
        ],
        "ranges": [
            {"id": "pool-bounds", "parameter": "pool_size", "min": {"value": 1, "unit": "thread"}, "max": {"value": 256, "unit": "thread"}},
            {"id": "backlog-bounds", "parameter": "backlog_capacity", "min": {"value": 0, "unit": "item"}, "max": {"value": 512, "unit": "item"}},
            {"id": "queue-bounds", "parameter": "queue_delay", "min": {"value": 100, "unit": "ms"}, "max": {"value": 10, "unit": "s"}},
        ],
        "services": {
            "thread-pool-service": {"reads": {"pool_size": "thread"}},
            "queue-service-seconds": {"reads": {"queue_delay": "s"}},
            "queue-service-millis": {"reads": {"queue_delay": "ms"}},
            "capacity-service": {"reads": {"backlog_capacity": "item"}},
        },
    }


def switch_interleaving_spec():
    return {
        "version": "switch-interleaving-v1",
        "switches": ["a", "b"],
        "parameters": {
            "x": {"unit": "count"},
            "z": {"unit": "count"},
        },
        "equations": [
            {"id": "base-x-one", "target": "x", "offset": {"value": 1, "unit": "count"}},
            {
                "id": "override-x-two",
                "target": "x",
                "offset": {"value": 2, "unit": "count"},
                "when": {"a": True},
            },
            {
                "id": "z-follows-x",
                "target": "z",
                "terms": [{"parameter": "x", "coefficient": 1}],
                "when": {"b": True},
            },
        ],
        "ranges": [
            {
                "id": "z-small-range",
                "parameter": "z",
                "min": {"value": 0, "unit": "count"},
                "max": {"value": 10, "unit": "count"},
                "when": {"b": True},
            }
        ],
        "services": {
            "x-reader-all": {"reads": {"x": "count"}},
            "strict-ab-reader": {
                "reads": {"x": "count", "z": "count"},
                "reachable_when": {"all": [{"switch": "a", "value": False}, {"switch": "b", "value": True}]},
            },
        },
    }


def internal_sum_spec(include_internal_service=False):
    services = {
        "public-config-service": {"reads": {"public_sum": "count"}},
    }
    if include_internal_service:
        services["internal-debug-service"] = {"reads": {"internal_a": "count"}}
    return {
        "version": "internal-sum-public-v1",
        "switches": [],
        "parameters": {
            "internal_a": {"unit": "count"},
            "internal_b": {"unit": "count"},
            "public_sum": {"unit": "count"},
        },
        "equations": [
            {
                "id": "public-sum-is-internals",
                "target": "public_sum",
                "terms": [
                    {"parameter": "internal_a", "coefficient": 1},
                    {"parameter": "internal_b", "coefficient": 1},
                ],
                "offset": {"value": 0, "unit": "count"},
            }
        ],
        "ranges": [
            {"id": "public-sum-fixed-120", "parameter": "public_sum", "min": "120", "max": "120"},
        ],
        "services": services,
    }


class NormalReleaseTests(unittest.TestCase):
    def test_normal_synthetic_release_is_approved_with_exact_units(self):
        report = preflight(normal_release_spec())
        self.assertTrue(report.approved, report.blockers)
        self.assertEqual(report.version, "release-2026-12-02-normal")
        self.assertEqual(report.combination_count, 2)
        self.assertEqual(report.combination_status_counts, {"unique": 2, "infeasible": 0, "multiple": 0})

        for combination in report.combinations:
            self.assertEqual(combination.status, "unique")
            self.assertEqual(combination.values["pool_size"], Fraction(64))
            self.assertEqual(combination.values["backlog_capacity"], Fraction(101))
            # 1500 ms is exactly 3/2 s after conversion to the canonical second.
            self.assertEqual(combination.values["queue_delay"], Fraction(3, 2))

        seconds_eval = report.services["queue-service-seconds"].evaluations[0]["parameters"]["queue_delay"]
        self.assertEqual(seconds_eval["canonical_value"], "3/2")
        self.assertEqual(seconds_eval["read_value"], "3/2")

        millis_eval = report.services["queue-service-millis"].evaluations[0]["parameters"]["queue_delay"]
        self.assertEqual(millis_eval["read_value"], "1500")

        capacity_eval = report.services["capacity-service"].evaluations[0]["parameters"]["backlog_capacity"]
        self.assertEqual(capacity_eval["read_value"], "101")

        # The report is JSON-serializable and preserves exact rational text.
        encoded = json.loads(report.to_json())
        self.assertTrue(encoded["approved"])
        self.assertEqual(encoded["combinations"][0]["unique_values"]["queue_delay"], "3/2")

    def test_example_normal_spec_file_is_valid_and_approved(self):
        example_path = ROOT / "examples" / "normal_release.json"
        if not example_path.exists():
            self.skipTest("examples/normal_release.json not present")
        with example_path.open(encoding="utf-8") as handle:
            spec = json.load(handle)
        report = preflight(spec)
        self.assertTrue(report.approved, report.blockers)


class SwitchInterleavingTests(unittest.TestCase):
    def test_each_switch_combination_is_enumerated_once_and_classified(self):
        report = preflight(switch_interleaving_spec())
        self.assertEqual(
            [combination.switches for combination in report.combinations],
            [
                {"a": False, "b": False},
                {"a": False, "b": True},
                {"a": True, "b": False},
                {"a": True, "b": True},
            ],
        )
        self.assertEqual(
            [combination.status for combination in report.combinations],
            ["multiple", "unique", "infeasible", "infeasible"],
        )
        self.assertEqual(report.combination_status_counts, {"unique": 1, "infeasible": 2, "multiple": 1})

        first = report.combinations[0]
        self.assertEqual(first.parameter_status["x"], "unique")
        self.assertEqual(first.parameter_status["z"], "multiple")
        self.assertIn("z", first.witnesses)

        strict_service = report.services["strict-ab-reader"]
        self.assertTrue(strict_service.ok, strict_service.blockers)
        self.assertEqual(strict_service.reachable_combinations, [1])
        self.assertEqual(
            strict_service.evaluations[0]["parameters"]["z"]["read_value"], "1"
        )

        all_x_service = report.services["x-reader-all"]
        self.assertFalse(all_x_service.ok)
        reasons = {blocker["reason"] for blocker in all_x_service.blockers}
        self.assertIn("reachable_combination_infeasible", reasons)

    def test_infeasible_switch_combo_returns_minimal_core(self):
        report = preflight(switch_interleaving_spec())
        combo = report.combinations[2]
        self.assertEqual(combo.status, "infeasible")
        core_ids = {item["id"] for item in combo.unsat_core}
        self.assertEqual(core_ids, {"base-x-one", "override-x-two"})

        spec = ConfigSpec.from_dict(switch_interleaving_spec())
        active_eqs = tuple(eq for eq in spec.equations if eq.when.matches({"a": True, "b": False}))
        active_ranges = tuple(rng for rng in spec.ranges if rng.when.matches({"a": True, "b": False}))
        core_eqs, core_ranges = extract_unsat_core(spec, active_eqs, active_ranges)
        core_constraints = build_inequalities(spec, core_eqs, core_ranges)
        self.assertFalse(is_feasible(core_constraints, len(spec.parameter_names)))

        # Removing any member of an inclusion-minimal core restores feasibility.
        for eq in core_eqs:
            trial_eqs = [item for item in core_eqs if item.id != eq.id]
            self.assertTrue(is_feasible(build_inequalities(spec, trial_eqs, core_ranges), 2))
        for rng in core_ranges:
            trial_ranges = [item for item in core_ranges if item.id != rng.id]
            self.assertTrue(is_feasible(build_inequalities(spec, core_eqs, trial_ranges), 2))

    def test_unit_conversion_is_applied_before_switch_interleaving(self):
        spec = {
            "version": "units-switch-interleaving",
            "switches": ["mode", "tight"],
            "parameters": {"queue_timeout": {"unit": "ms"}},
            "equations": [
                {
                    "id": "modern-timeout-1s",
                    "target": "queue_timeout",
                    "offset": {"value": 1, "unit": "s"},
                    "when": {"mode": False},
                },
                {
                    "id": "legacy-timeout-1500ms",
                    "target": "queue_timeout",
                    "offset": {"value": 1500, "unit": "ms"},
                    "when": {"mode": True},
                },
            ],
            "ranges": [
                {
                    "id": "base-time-range",
                    "parameter": "queue_timeout",
                    "min": {"value": 100, "unit": "ms"},
                    "max": {"value": 2, "unit": "s"},
                },
                {
                    "id": "tight-max-1200ms",
                    "parameter": "queue_timeout",
                    "max": {"value": 1200, "unit": "ms"},
                    "when": {"tight": True},
                },
            ],
            "services": {
                "all-queue-ms": {"reads": {"queue_timeout": "ms"}},
                "modern-only-ms": {
                    "reads": {"queue_timeout": "ms"},
                    "reachable_when": {"mode": False},
                },
                "legacy-loose-seconds": {
                    "reads": {"queue_timeout": "s"},
                    "reachable_when": {"mode": True, "tight": False},
                },
            },
        }
        report = preflight(spec)
        self.assertEqual(
            [combination.status for combination in report.combinations],
            ["unique", "unique", "unique", "infeasible"],
        )
        self.assertEqual(report.combinations[0].values["queue_timeout"], Fraction(1))
        self.assertEqual(report.combinations[2].values["queue_timeout"], Fraction(3, 2))

        modern = report.services["modern-only-ms"]
        self.assertTrue(modern.ok, modern.blockers)
        self.assertEqual(modern.reachable_combinations, [0, 1])
        self.assertEqual(
            [
                evaluation["parameters"]["queue_timeout"]["read_value"]
                for evaluation in modern.evaluations
            ],
            ["1000", "1000"],
        )

        legacy = report.services["legacy-loose-seconds"]
        self.assertTrue(legacy.ok, legacy.blockers)
        self.assertEqual(legacy.reachable_combinations, [2])
        self.assertEqual(
            legacy.evaluations[0]["parameters"]["queue_timeout"]["read_value"],
            "3/2",
        )

        all_queue = report.services["all-queue-ms"]
        self.assertFalse(all_queue.ok)
        self.assertEqual(all_queue.blockers[0]["combination"], 3)
        core_ids = {item["id"] for item in report.combinations[3].unsat_core}
        self.assertEqual(core_ids, {"legacy-timeout-1500ms", "tight-max-1200ms"})


class UnsatCoreAndWitnessTests(unittest.TestCase):
    def test_core_excludes_redundant_constraint(self):
        spec_data = {
            "version": "core-v1",
            "parameters": {"x": "count", "y": "count"},
            "equations": [
                {"id": "eq-x-is-1", "target": "x", "offset": {"value": 1, "unit": "count"}},
                {"id": "eq-y-is-2", "target": "y", "offset": {"value": 2, "unit": "count"}},
            ],
            "ranges": [
                {"id": "range-x-ge-2", "parameter": "x", "min": {"value": 2, "unit": "count"}},
            ],
            "services": {},
        }
        report = preflight(spec_data)
        combo = report.combinations[0]
        self.assertEqual(combo.status, "infeasible")
        self.assertEqual(
            {item["id"] for item in combo.unsat_core},
            {"eq-x-is-1", "range-x-ge-2"},
        )

    def test_blocked_read_parameter_has_two_distinct_verified_witness_values(self):
        spec_data = {
            "version": "witness-v1",
            "parameters": {"x": "count", "y": "count"},
            "equations": [
                {"id": "sum-ten", "coeffs": {"x": 1, "y": 1}, "rhs": {"value": 10, "unit": "count"}},
            ],
            "ranges": [
                {"id": "x-bounds", "parameter": "x", "min": 0, "max": 10},
                {"id": "y-bounds", "parameter": "y", "min": 0, "max": 10},
            ],
            "services": {"x-reader": {"reads": {"x": "count"}}},
        }
        report = preflight(spec_data)
        self.assertFalse(report.approved)
        blocker = report.services["x-reader"].blockers[0]
        self.assertEqual(blocker["reason"], "read_parameter_not_unique")
        witness = blocker["witness"]
        self.assertIsNotNone(witness)
        first = Fraction(witness["first_parameter_value"])
        second = Fraction(witness["second_parameter_value"])
        self.assertNotEqual(first, second)
        self.assertEqual(Fraction(witness["first_assignment"]["x"]), first)
        self.assertEqual(Fraction(witness["second_assignment"]["x"]), second)
        self.assertIn("x", witness["differences"])
        self.assertTrue(0 <= first <= 10 and 0 <= second <= 10)
        self.assertEqual(
            Fraction(witness["first_assignment"]["x"]) + Fraction(witness["first_assignment"]["y"]),
            10,
        )
        self.assertEqual(
            Fraction(witness["second_assignment"]["x"]) + Fraction(witness["second_assignment"]["y"]),
            10,
        )


class InternalSumProjectionTests(unittest.TestCase):
    def test_internal_degrees_of_freedom_do_not_block_unique_public_sum(self):
        report = preflight(internal_sum_spec(include_internal_service=False))
        self.assertTrue(report.approved, report.blockers)
        combo = report.combinations[0]
        self.assertEqual(combo.status, "multiple")
        self.assertEqual(combo.parameter_status["internal_a"], "multiple")
        self.assertEqual(combo.parameter_status["internal_b"], "multiple")
        self.assertEqual(combo.parameter_status["public_sum"], "unique")
        self.assertEqual(combo.values["public_sum"], Fraction(120))

        witness = combo.witnesses["internal_a"]
        self.assertEqual(witness["first_assignment"]["public_sum"], "120")
        self.assertEqual(witness["second_assignment"]["public_sum"], "120")
        self.assertNotEqual(
            witness["first_assignment"]["internal_a"],
            witness["second_assignment"]["internal_a"],
        )
        self.assertIn("internal_b", witness["differences"])

    def test_internal_reader_is_blocked_but_public_service_remains_ok(self):
        report = preflight(internal_sum_spec(include_internal_service=True))
        self.assertFalse(report.approved)
        self.assertTrue(report.services["public-config-service"].ok)
        internal_service = report.services["internal-debug-service"]
        self.assertFalse(internal_service.ok)
        self.assertEqual(internal_service.blockers[0]["parameter"], "internal_a")
        self.assertEqual(
            internal_service.blockers[0]["reason"], "read_parameter_not_unique"
        )
        self.assertIsNotNone(internal_service.blockers[0]["witness"])


class ReachabilityAndLimitsTests(unittest.TestCase):
    def test_service_reachable_predicate_filters_combinations(self):
        spec_data = {
            "version": "reachability-v1",
            "switches": ["region"],
            "parameters": {"x": "count"},
            "equations": [
                {"id": "x-one", "target": "x", "offset": 1},
                {"id": "x-two-if-region", "target": "x", "offset": 2, "when": {"region": True}},
            ],
            "services": {
                "outside-reader": {
                    "reads": {"x": "count"},
                    "reachable_when": {"region": False},
                },
                "all-reader": {"reads": {"x": "count"}},
                "region-reader": {
                    "reads": {"x": "count"},
                    "reachable_when": {"region": True},
                },
            },
        }
        report = preflight(spec_data)
        self.assertEqual(report.combination_status_counts, {"unique": 1, "infeasible": 1, "multiple": 0})
        self.assertTrue(report.services["outside-reader"].ok)
        self.assertEqual(report.services["outside-reader"].reachable_combinations, [0])
        self.assertFalse(report.services["all-reader"].ok)
        self.assertFalse(report.services["region-reader"].ok)
        self.assertEqual(report.services["region-reader"].reachable_combinations, [1])
        self.assertEqual(
            report.services["region-reader"].blockers[0]["reason"],
            "reachable_combination_infeasible",
        )

    def test_at_most_eight_parameters_accepted_and_nine_rejected(self):
        eight = {
            "version": "eight-params",
            "parameters": {f"p{i}": "count" for i in range(8)},
            "equations": [
                {"id": f"abs-p{i}", "target": f"p{i}", "offset": i + 1}
                for i in range(8)
            ],
            "services": {},
        }
        report = preflight(eight)
        self.assertEqual(len(report.parameter_names), 8)
        self.assertEqual(report.combinations[0].status, "unique")

        nine = dict(eight)
        nine["version"] = "nine-params"
        nine["parameters"] = {f"p{i}": "count" for i in range(9)}
        nine["equations"] = [
            {"id": f"abs-p{i}", "target": f"p{i}", "offset": i + 1}
            for i in range(9)
        ]
        with self.assertRaises(SpecError):
            preflight(nine)


if __name__ == "__main__":
    unittest.main()
