import unittest

from privacy_light.verifier import (
    DelayInterval,
    AcceptanceSpec,
    verify,
    check_ordering,
    validate_trajectory,
    enumerate_assignments,
    conservative_gap_analysis,
    COMPONENTS,
)
from privacy_light.signals import simulate


def base_kwargs(**overrides):
    kwargs = dict(
        power_edges=[(0, 1), (40, 0)],
        capture_edges=[(10, 1), (30, 0)],
        primary_edges=[(8, 1), (32, 0)],
        backup_edges=[],
        power_delay=DelayInterval(0, 0),
        capture_delay=DelayInterval(0, 0),
        primary_delay=DelayInterval(0, 0),
        backup_delay=DelayInterval(0, 0),
        debounce=DelayInterval(0, 0),
        hold=DelayInterval(0, 0),
        lead_margin=2,
        tail_margin=2,
    )
    kwargs.update(overrides)
    return kwargs


class TestCleanAcceptance(unittest.TestCase):
    def test_all_assignments_clean_when_light_covers_margins(self):
        spec = AcceptanceSpec(**base_kwargs())
        result = verify(spec)
        self.assertTrue(result.accepted)
        self.assertEqual(result.total_assignments, 1)
        self.assertEqual(result.clean_assignments, 1)
        self.assertIsNone(result.shortest_violation)
        self.assertEqual(result.conservative_dark_gaps, [])
        self.assertFalse(result.conservative_false_gap)

    def test_multi_assignment_all_clean(self):
        spec = AcceptanceSpec(**base_kwargs(
            primary_edges=[(6, 1), (32, 0)],
            primary_delay=DelayInterval(0, 2),
        ))
        result = verify(spec)
        self.assertTrue(result.accepted)
        self.assertEqual(result.total_assignments, 3)
        self.assertEqual(result.clean_assignments, 3)


class TestRealViolation(unittest.TestCase):
    def test_late_light_shortest_violation_and_replay(self):
        # Light on at 12 but required window starts at 8.
        spec = AcceptanceSpec(**base_kwargs(primary_edges=[(12, 1), (32, 0)]))
        result = verify(spec)
        self.assertFalse(result.accepted)
        self.assertEqual(result.clean_assignments, 0)
        violation = result.shortest_violation
        self.assertEqual(violation.interval, (8, 12))
        self.assertEqual(violation.length, 4)
        # The replay bundle must reproduce the same dark interval.
        self.assertIn(violation.interval, violation.replay.dark_intervals)

    def test_tail_margin_violation(self):
        # Light off at 28, sampling ends at 30, tail margin 2 -> need light to 32.
        spec = AcceptanceSpec(**base_kwargs(primary_edges=[(8, 1), (28, 0)]))
        result = verify(spec)
        self.assertFalse(result.accepted)
        self.assertEqual(result.shortest_violation.interval, (28, 32))


class TestConservativeFalseGap(unittest.TestCase):
    def test_correlated_edges_make_conservative_false_gap(self):
        # Two primary request pulses with a 1-unit gap, one component delay
        # interval [0,3], and a fixed hold of 1.  Every real run shifts all
        # edges together and hold bridges the 1-unit gap, so it is always lit.
        # The conservative per-edge extremes (off at low delay, on at high
        # delay) widen the gap beyond the hold envelope -> false dark gap.
        spec = AcceptanceSpec(**base_kwargs(
            primary_edges=[(5, 1), (13, 0), (14, 1), (34, 0)],
            primary_delay=DelayInterval(0, 3),
            hold=DelayInterval(1, 1),
        ))
        result = verify(spec)
        self.assertTrue(result.accepted, "exhaustive check must find every run lit")
        self.assertEqual(result.clean_assignments, 4)
        self.assertEqual(result.conservative_dark_gaps, [(14, 17)])
        self.assertTrue(result.conservative_false_gap)

    def test_standalone_conservative_analysis_matches(self):
        spec = AcceptanceSpec(**base_kwargs(
            primary_edges=[(5, 1), (13, 0), (14, 1), (34, 0)],
            primary_delay=DelayInterval(0, 3),
            hold=DelayInterval(1, 1),
        ))
        self.assertEqual(conservative_gap_analysis(spec), [(14, 17)])


class TestVariablePowerSaveGating(unittest.TestCase):
    def _spec(self):
        # Two capture sessions with a power-save gate between them.  The power
        # recovery delay [1,2] changes when the second sampling segment starts
        # relative to the backup light's debounced on-edge at t=29.
        return AcceptanceSpec(
            power_edges=[(0, 1), (25, 0), (28, 1), (50, 0)],
            capture_edges=[(10, 1), (22, 0), (29, 1), (40, 0)],
            primary_edges=[(8, 1), (25, 0)],
            backup_edges=[(28, 1), (40, 0)],
            power_delay=DelayInterval(1, 2),
            capture_delay=DelayInterval(0, 0),
            primary_delay=DelayInterval(0, 0),
            backup_delay=DelayInterval(0, 0),
            debounce=DelayInterval(1, 1),
            hold=DelayInterval(0, 0),
            lead_margin=1,
            tail_margin=1,
        )

    def test_one_assignment_clean_one_violates(self):
        spec = self._spec()
        result = verify(spec)
        self.assertFalse(result.accepted)
        self.assertEqual(result.total_assignments, 2)
        self.assertEqual(result.clean_assignments, 1)
        violation = result.shortest_violation
        self.assertEqual(violation.interval, (28, 29))
        self.assertEqual(violation.length, 1)
        self.assertEqual(violation.assignment["power"], 1)

    def test_replay_distinguishes_the_two_gating_orders(self):
        spec = self._spec()
        clean, dirty = [], []
        for assignment in enumerate_assignments(spec):
            replay = simulate(
                spec.power_edges, spec.capture_edges, spec.primary_edges,
                spec.backup_edges, assignment,
                debounce=assignment["debounce"], hold=assignment["hold"],
                lead_margin=spec.lead_margin, tail_margin=spec.tail_margin,
            )
            (clean if not replay.dark_intervals else dirty).append(
                (assignment["power"], replay.sampling_intervals, replay.dark_intervals)
            )
        # Delay 1 recovers power early but the lead window opens before the
        # backup light is ready; delay 2 shifts sampling so the window is lit.
        self.assertEqual([row[0] for row in clean], [2])
        self.assertEqual([row[0] for row in dirty], [1])
        self.assertEqual(dirty[0][2], [(28, 29)])


class TestDebounceRevocation(unittest.TestCase):
    def test_short_pulse_revoked_only_at_high_threshold(self):
        # Primary request pulse length 4. It survives thresholds 1..4 but is
        # strictly shorter than threshold 5, so it is revoked completely there.
        spec = AcceptanceSpec(**base_kwargs(
            primary_edges=[(8, 1), (12, 0)],
            backup_edges=[(9, 1), (32, 0)],
            debounce=DelayInterval(1, 5),
            lead_margin=1,
            tail_margin=1,
        ))
        result = verify(spec)
        self.assertFalse(result.accepted)
        by_threshold = {
            replay.assignment["debounce"]: replay
            for replay in result.replays
        }
        # Every surviving threshold still emits a primary lit interval.
        for threshold in (1, 2, 3, 4):
            self.assertTrue(by_threshold[threshold].primary_intervals)
        # Only the revoking threshold empties the primary path entirely.
        self.assertEqual(by_threshold[5].primary_intervals, [])
        # Revocation produces the longest dark interval of the whole family.
        revoked_dark = sum(
            end - start for start, end in by_threshold[5].dark_intervals
        )
        for threshold in (1, 2, 3, 4):
            other_dark = sum(
                end - start for start, end in by_threshold[threshold].dark_intervals
            )
            self.assertGreater(revoked_dark, other_dark)


class TestBrightnessHold(unittest.TestCase):
    def test_hold_interval_changes_acceptance(self):
        # Sampling 10..30 with tail margin 2 requires light until 32. The light
        # request ends at 14, so hold h extends it to 14+h. Hold 17 reaches 31
        # (one-unit dark gap), hold 18 reaches 32 and fully covers the window.
        spec = AcceptanceSpec(**base_kwargs(
            primary_edges=[(8, 1), (14, 0)],
            hold=DelayInterval(3, 18),
        ))
        result = verify(spec)
        self.assertFalse(result.accepted)
        by_hold = {
            replay.assignment["hold"]: replay.dark_intervals
            for replay in result.replays
        }
        self.assertEqual(by_hold[3], [(17, 32)])
        self.assertEqual(by_hold[17], [(31, 32)])
        self.assertEqual(by_hold[18], [])
        # Shortest dark interval is the single unit at the largest failing hold.
        self.assertEqual(result.shortest_violation.interval, (31, 32))
        self.assertEqual(result.shortest_violation.assignment["hold"], 17)

    def test_sufficient_hold_accepts(self):
        spec = AcceptanceSpec(**base_kwargs(
            primary_edges=[(8, 1), (14, 0)],
            hold=DelayInterval(18, 18),
        ))
        self.assertTrue(verify(spec).accepted)


class TestBrighterWins(unittest.TestCase):
    def test_backup_covers_primary_gap(self):
        spec = AcceptanceSpec(**base_kwargs(
            primary_edges=[(8, 1), (16, 0)],
            backup_edges=[(16, 1), (32, 0)],
        ))
        result = verify(spec)
        self.assertTrue(result.accepted)
        replay = result.replays[0]
        self.assertEqual(replay.light_intervals, [(8, 32)])


class TestInputValidation(unittest.TestCase):
    def test_delay_interval_bounds(self):
        with self.assertRaises(ValueError):
            DelayInterval(3, 2)
        with self.assertRaises(ValueError):
            DelayInterval(-1, 2)

    def test_trajectory_must_be_closed_and_alternating(self):
        with self.assertRaises(ValueError):
            validate_trajectory([(1, 1)], "x")
        with self.assertRaises(ValueError):
            validate_trajectory([(1, 1), (2, 1), (3, 0)], "x")
        with self.assertRaises(ValueError):
            validate_trajectory([(2, 1), (1, 0)], "x")

    def test_empty_backup_allowed_other_paths_not(self):
        validate_trajectory([], "backup", allow_empty=True)
        with self.assertRaises(ValueError):
            validate_trajectory([], "primary")

    def test_ordering_capture_on_requires_power(self):
        with self.assertRaises(ValueError):
            check_ordering(
                power_edges=[(5, 1), (40, 0)],
                capture_edges=[(1, 1), (10, 0)],
            )

    def test_ordering_power_off_requires_capture_off(self):
        with self.assertRaises(ValueError):
            check_ordering(
                power_edges=[(0, 1), (15, 0)],
                capture_edges=[(10, 1), (20, 0)],
            )

    def test_ordering_accepts_nested_requests(self):
        check_ordering(
            power_edges=[(0, 1), (40, 0)],
            capture_edges=[(10, 1), (30, 0)],
        )

    def test_assignment_cap_enforced(self):
        spec = AcceptanceSpec(**base_kwargs(
            primary_delay=DelayInterval(0, 9),
            max_assignments=5,
        ))
        with self.assertRaises(ValueError):
            enumerate_assignments(spec)

    def test_enumeration_uses_canonical_component_order(self):
        spec = AcceptanceSpec(**base_kwargs(
            power_delay=DelayInterval(0, 1),
            primary_delay=DelayInterval(0, 1),
        ))
        assignments = enumerate_assignments(spec)
        self.assertEqual(len(assignments), 4)
        self.assertEqual(list(assignments[0].keys()), list(COMPONENTS))
        powers = [a["power"] for a in assignments]
        self.assertEqual(powers, [0, 0, 1, 1])


class TestBoundaryConditions(unittest.TestCase):
    def test_zero_delays_zero_margins_accept(self):
        spec = AcceptanceSpec(
            power_edges=[(0, 1), (10, 0)],
            capture_edges=[(2, 1), (8, 0)],
            primary_edges=[(2, 1), (8, 0)],
            backup_edges=[],
            power_delay=DelayInterval(0, 0),
            capture_delay=DelayInterval(0, 0),
            primary_delay=DelayInterval(0, 0),
            backup_delay=DelayInterval(0, 0),
            debounce=DelayInterval(0, 0),
            hold=DelayInterval(0, 0),
            lead_margin=0,
            tail_margin=0,
        )
        result = verify(spec)
        self.assertTrue(result.accepted)
        self.assertEqual(result.replays[0].required_windows, [(2, 8)])

    def test_lead_margin_can_open_window_before_time_origin(self):
        spec = AcceptanceSpec(
            power_edges=[(0, 1), (10, 0)],
            capture_edges=[(1, 1), (8, 0)],
            primary_edges=[(0, 1), (8, 0)],
            backup_edges=[],
            power_delay=DelayInterval(0, 0),
            capture_delay=DelayInterval(0, 0),
            primary_delay=DelayInterval(0, 0),
            backup_delay=DelayInterval(0, 0),
            debounce=DelayInterval(0, 0),
            hold=DelayInterval(0, 0),
            lead_margin=3,
            tail_margin=0,
        )
        result = verify(spec)
        replay = result.replays[0]
        self.assertEqual(replay.required_windows, [(-2, 8)])
        # No hardware can be lit before t=0, so the pre-origin part is a gap.
        self.assertEqual(replay.dark_intervals, [(-2, 0)])
        self.assertFalse(result.accepted)

    def test_fixed_delay_preserves_pulse_width_across_edges(self):
        assignment = {"power": 0, "capture": 0, "primary": 5, "backup": 0}
        replay = simulate(
            power_edges=[(0, 1), (20, 0)],
            capture_edges=[(2, 1), (15, 0)],
            primary_edges=[(3, 1), (12, 0)],
            backup_edges=[],
            assignment=assignment,
            debounce=0,
            hold=0,
            lead_margin=1,
            tail_margin=1,
        )
        # Request pulse width 9 must survive the shared fixed delay unchanged.
        self.assertEqual(replay.primary_intervals, [(8, 17)])
        self.assertEqual(replay.primary_intervals[0][1] - replay.primary_intervals[0][0], 9)


if __name__ == "__main__":
    unittest.main()
