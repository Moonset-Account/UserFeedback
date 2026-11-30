"""Input validation and coercion tests for :mod:`evidence_locator.model`."""

import unittest

from evidence_locator import InputError, Position, Sensor, build_problem
from evidence_locator.model import DIRECT, REFLECTION


SIMPLE_SENSORS = [("S1", 0), ("S2", 0)]
SIMPLE_POSITIONS = ["P1"]
SIMPLE_DURATIONS = {"P1": {"S1": 5, "S2": 7}}
SIMPLE_PULSES = [
    {"windows": {"S1": (5, 5), "S2": (7, 7)}, "label": "A"},
    {"windows": {"S1": (6, 6), "S2": (8, 8)}, "label": "B"},
]


def make(**overrides):
    kwargs = dict(
        sensors=SIMPLE_SENSORS,
        positions=SIMPLE_POSITIONS,
        durations=SIMPLE_DURATIONS,
        pulses=SIMPLE_PULSES,
    )
    kwargs.update(overrides)
    return build_problem(**kwargs)


class SensorCoercionTests(unittest.TestCase):
    def test_known_offset_tuple(self):
        problem = make(sensors=[("S1", 3), ("S2", 4)])
        self.assertEqual(problem.sensors[0].offset_lo, 3)
        self.assertEqual(problem.sensors[0].offset_hi, 3)
        self.assertTrue(problem.sensors[0].admits(3))
        self.assertFalse(problem.sensors[0].admits(4))

    def test_bounded_offset_tuple(self):
        problem = make(sensors=[("S1", -1, 2), ("S2", 0, 0)])
        self.assertEqual(problem.sensors[0].offset_range, (-1, 2))
        self.assertTrue(problem.sensors[0].admits(-1))
        self.assertTrue(problem.sensors[0].admits(2))
        self.assertFalse(problem.sensors[0].admits(3))

    def test_unbounded_offset_default(self):
        problem = make(sensors=[("S1",), ("S2",)])
        self.assertEqual(problem.sensors[0].offset_range, (None, None))
        self.assertTrue(problem.sensors[0].admits(-10**9))

    def test_mapping_forms(self):
        problem = make(
            sensors=[{"name": "S1", "offset": 2}, {"name": "S2", "offset_lo": 0,
                                                   "offset_hi": 1}]
        )
        self.assertEqual(problem.sensors[0].offset_range, (2, 2))
        self.assertEqual(problem.sensors[1].offset_range, (0, 1))

    def test_sensor_object_passthrough(self):
        problem = make(sensors=[Sensor.known("S1", 1), Sensor("S2", 0, 2)])
        self.assertEqual(problem.sensors[0].offset_range, (1, 1))

    def test_reversed_bounds_rejected(self):
        with self.assertRaises(InputError):
            Sensor("S1", 5, 4)

    def test_non_int_offset_rejected(self):
        with self.assertRaises(InputError):
            Sensor("S1", 0.5)

    def test_duplicate_sensor_names_rejected(self):
        with self.assertRaises(InputError):
            make(sensors=[("S1", 0), ("S1", 0)])

    def test_empty_sensor_list_rejected(self):
        with self.assertRaises(InputError):
            make(sensors=[])


class PositionCoercionTests(unittest.TestCase):
    def test_plain_string(self):
        problem = make(positions=["P1"])
        self.assertEqual(problem.positions[0].name, "P1")
        self.assertIsNone(problem.positions[0].region)

    def test_tuple_with_region(self):
        problem = make(positions=[("P1", 1.0, 2.0, "R")])
        self.assertEqual(problem.positions[0].region, "R")

    def test_mapping(self):
        problem = make(positions=[{"name": "P1", "region": "R"}])
        self.assertEqual(problem.positions[0].region, "R")

    def test_duplicate_position_names_rejected(self):
        with self.assertRaises(InputError):
            make(positions=["P1", "P1"])

    def test_empty_positions_rejected(self):
        with self.assertRaises(InputError):
            make(positions=[], durations={})

    def test_non_numeric_coordinate_rejected(self):
        with self.assertRaises(InputError):
            Position("P1", "x", 0)


class DurationValidationTests(unittest.TestCase):
    def test_flat_table_is_direct_only(self):
        problem = make()
        self.assertEqual(problem.paths_for("P1"), (DIRECT,))

    def test_two_paths(self):
        durations = {"P1": {DIRECT: {"S1": 5, "S2": 7},
                            REFLECTION: {"S1": 6, "S2": 8}}}
        problem = make(durations=durations)
        self.assertEqual(problem.paths_for("P1"), (DIRECT, REFLECTION))
        self.assertEqual(problem.durations["P1"][REFLECTION]["S2"], 8)

    def test_missing_position_rejected(self):
        with self.assertRaises(InputError):
            make(durations={})

    def test_missing_sensor_in_duration_rejected(self):
        with self.assertRaises(InputError):
            make(durations={"P1": {"S1": 5}})

    def test_unknown_sensor_in_duration_rejected(self):
        with self.assertRaises(InputError):
            make(durations={"P1": {"S1": 5, "S2": 7, "S3": 1}})

    def test_negative_duration_rejected(self):
        with self.assertRaises(InputError):
            make(durations={"P1": {"S1": -1, "S2": 7}})

    def test_float_duration_rejected(self):
        with self.assertRaises(InputError):
            make(durations={"P1": {"S1": 5.0, "S2": 7}})

    def test_bool_duration_rejected(self):
        with self.assertRaises(InputError):
            make(durations={"P1": {"S1": True, "S2": 7}})


class PulseValidationTests(unittest.TestCase):
    def test_exactly_two_pulses_required(self):
        with self.assertRaises(InputError):
            make(pulses=[SIMPLE_PULSES[0]])
        with self.assertRaises(InputError):
            make(pulses=SIMPLE_PULSES + [SIMPLE_PULSES[0]])

    def test_one_missing_channel_inferred(self):
        pulses = [
            {"windows": {"S1": (5, 5)}, "label": "A"},
            SIMPLE_PULSES[1],
        ]
        problem = make(pulses=pulses)
        self.assertEqual(problem.pulses[0].missing_sensor, "S2")

    def test_two_missing_channels_rejected(self):
        pulses = [{"windows": {}, "label": "A"}, SIMPLE_PULSES[1]]
        with self.assertRaises(InputError):
            make(pulses=pulses)

    def test_explicit_missing_sensor_ok(self):
        pulses = [
            {"windows": {"S1": (5, 5)}, "missing_sensor": "S2", "label": "A"},
            SIMPLE_PULSES[1],
        ]
        problem = make(pulses=pulses)
        self.assertEqual(problem.pulses[0].missing_sensor, "S2")

    def test_missing_sensor_with_window_rejected(self):
        pulses = [
            {"windows": {"S1": (5, 5), "S2": (7, 7)},
             "missing_sensor": "S2", "label": "A"},
            SIMPLE_PULSES[1],
        ]
        with self.assertRaises(InputError):
            make(pulses=pulses)

    def test_unknown_missing_sensor_rejected(self):
        pulses = [
            {"windows": {"S1": (5, 5)}, "missing_sensor": "S9", "label": "A"},
            SIMPLE_PULSES[1],
        ]
        with self.assertRaises(InputError):
            make(pulses=pulses)

    def test_reversed_window_rejected(self):
        pulses = [
            {"windows": {"S1": (6, 5), "S2": (7, 7)}, "label": "A"},
            SIMPLE_PULSES[1],
        ]
        with self.assertRaises(InputError):
            make(pulses=pulses)

    def test_unknown_sensor_window_rejected(self):
        pulses = [
            {"windows": {"S1": (5, 5), "S2": (7, 7), "S3": (0, 0)},
             "label": "A"},
            SIMPLE_PULSES[1],
        ]
        with self.assertRaises(InputError):
            make(pulses=pulses)

    def test_float_window_rejected(self):
        pulses = [
            {"windows": {"S1": (5.0, 5.0), "S2": (7, 7)}, "label": "A"},
            SIMPLE_PULSES[1],
        ]
        with self.assertRaises(InputError):
            make(pulses=pulses)


if __name__ == "__main__":
    unittest.main()
