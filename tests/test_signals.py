import unittest

from privacy_light.signals import (
    delay_edges,
    debounce_edges,
    edges_to_intervals,
    apply_hold,
    signal_path_intervals,
    effective_light_intervals,
    real_sampling_intervals,
    light_value_at,
    simulate,
)


class TestEdgeProcessing(unittest.TestCase):
    def test_delay_shifts_every_edge_by_same_value(self):
        # One fixed delay reused on every edge of the component.
        self.assertEqual(delay_edges([(1, 1), (5, 0)], 3), [(4, 1), (8, 0)])

    def test_debounce_passes_stable_pulse(self):
        # Pulse length 4, threshold 2: both edges mature, shifted by threshold.
        self.assertEqual(debounce_edges([(5, 1), (9, 0)], 2), [(7, 1), (11, 0)])

    def test_debounce_revokes_short_pulse(self):
        # Pulse strictly shorter than threshold disappears entirely.
        self.assertEqual(debounce_edges([(8, 1), (10, 0)], 3), [])

    def test_debounce_equal_length_survives(self):
        self.assertEqual(debounce_edges([(8, 1), (10, 0)], 2), [(10, 1), (12, 0)])

    def test_debounce_cancels_pending_opposite_edge(self):
        # A long on-pulse with an embedded short off-glitch: the glitch is
        # revoked and the surrounding on state survives as one lit interval.
        edges = [(0, 1), (10, 0), (11, 1), (20, 0)]
        self.assertEqual(debounce_edges(edges, 3), [(3, 1), (23, 0)])

    def test_debounce_zero_is_passthrough(self):
        edges = [(1, 1), (2, 0)]
        self.assertEqual(debounce_edges(edges, 0), edges)

    def test_edges_to_intervals_closed_train(self):
        self.assertEqual(
            edges_to_intervals([(1, 1), (4, 0), (8, 1), (10, 0)]),
            [(1, 4), (8, 10)],
        )

    def test_edges_to_intervals_rejects_open_train(self):
        with self.assertRaises(ValueError):
            edges_to_intervals([(1, 1)])


class TestHoldAndComposition(unittest.TestCase):
    def test_hold_extends_and_merges_retrigger_style(self):
        # Two pulses separated by 1 unit; hold of 2 extends the first past the
        # second on-edge, so they merge into one continuous lit interval.
        merged = apply_hold([(0, 5), (6, 10)], 2)
        self.assertEqual(merged, [(0, 12)])

    def test_signal_path_full_chain(self):
        # delay 1 + debounce 2 on a length-5 request pulse, then hold 1.
        lit = signal_path_intervals([(0, 1), (5, 0)], delay=1, debounce=2, hold=1)
        # delayed edges (1,1),(6,0) -> debounced (3,1),(8,0) -> hold -> (3,9)
        self.assertEqual(lit, [(3, 9)])

    def test_brighter_wins_is_union(self):
        primary = [(0, 10)]
        backup = [(8, 20)]
        self.assertEqual(effective_light_intervals(primary, backup), [(0, 20)])

    def test_real_sampling_requires_power_and_capture(self):
        power = [(0, 100)]
        capture = [(20, 40), (60, 80)]
        self.assertEqual(real_sampling_intervals(power, capture), [(20, 40), (60, 80)])

    def test_light_value_point_query(self):
        intervals = [(2, 5)]
        self.assertEqual(light_value_at(intervals, 1), 0)
        self.assertEqual(light_value_at(intervals, 2), 1)
        self.assertEqual(light_value_at(intervals, 4), 1)
        self.assertEqual(light_value_at(intervals, 5), 0)


class TestSimulation(unittest.TestCase):
    def _assignment(self, **overrides):
        base = {"power": 0, "capture": 0, "primary": 0, "backup": 0}
        base.update(overrides)
        return base

    def test_sampling_window_includes_lead_and_tail_margins(self):
        result = simulate(
            power_edges=[(0, 1), (30, 0)],
            capture_edges=[(10, 1), (20, 0)],
            primary_edges=[(8, 1), (22, 0)],
            backup_edges=[],
            assignment=self._assignment(),
            debounce=0,
            hold=0,
            lead_margin=2,
            tail_margin=2,
        )
        self.assertEqual(result.sampling_intervals, [(10, 20)])
        self.assertEqual(result.required_windows, [(8, 22)])
        self.assertEqual(result.violations, [])

    def test_late_light_creates_lead_violation(self):
        result = simulate(
            power_edges=[(0, 1), (30, 0)],
            capture_edges=[(10, 1), (20, 0)],
            primary_edges=[(12, 1), (22, 0)],
            backup_edges=[],
            assignment=self._assignment(),
            debounce=0,
            hold=0,
            lead_margin=2,
            tail_margin=2,
        )
        # Required from 8; light only from 12 -> dark [8,12).
        self.assertEqual(result.dark_intervals, [(8, 12)])

    def test_fixed_delay_reused_on_both_edges(self):
        # A component delay of 3 must shift both the on and off edge together.
        result = simulate(
            power_edges=[(0, 1), (30, 0)],
            capture_edges=[(10, 1), (20, 0)],
            primary_edges=[(8, 1), (18, 0)],
            backup_edges=[],
            assignment=self._assignment(primary=3),
            debounce=0,
            hold=0,
            lead_margin=1,
            tail_margin=1,
        )
        self.assertEqual(result.primary_intervals, [(11, 21)])


if __name__ == "__main__":
    unittest.main()
