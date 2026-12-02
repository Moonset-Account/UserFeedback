"""Tests for the explicit offset conversion tables and overlap flags."""

import unittest
from datetime import datetime

from replay_invites.timezones import (
    LocalTimeGapError,
    OffsetRule,
    TimezoneRegistry,
    UnknownZoneError,
    ZoneTable,
    coerce_instant,
    parse_iso_instant,
)

FALL_TABLE = {
    "overlap_policy": "early",
    "rules": [
        {"at_utc": "2020-01-01T00:00:00Z", "offset_minutes": -300, "abbr": "EST"},
        {"at_utc": "2026-03-08T07:00:00Z", "offset_minutes": -240, "abbr": "EDT"},
        {"at_utc": "2026-11-01T06:00:00Z", "offset_minutes": -300, "abbr": "EST"},
    ],
}


class OffsetTableTests(unittest.TestCase):
    def setUp(self):
        self.registry = TimezoneRegistry.from_dict({
            "TZ/Fall": FALL_TABLE,
            "TZ/Shanghai": {
                "overlap_policy": "early",
                "rules": [
                    {"at_utc": "2020-01-01T00:00:00Z", "offset_minutes": 480, "abbr": "CST"}
                ],
            },
        })

    def test_fixed_offset_round_trip(self):
        zone = self.registry.get("TZ/Shanghai")
        wall = datetime(2026, 10, 20, 11, 30)
        resolved = zone.resolve_local(wall)
        self.assertEqual(resolved.utc, datetime(2026, 10, 20, 3, 30, tzinfo=resolved.utc.tzinfo))
        self.assertEqual(resolved.offset_minutes, 480)
        self.assertEqual(resolved.pass_label, "unique")
        back_wall, rule = zone.utc_to_wall(resolved.utc)
        self.assertEqual(back_wall, wall)
        self.assertEqual(rule.abbr, "CST")

    def test_overlap_has_two_candidates_and_early_flag_wins_by_default(self):
        zone = self.registry.get("TZ/Fall")
        wall = datetime(2026, 11, 1, 1, 30)
        candidates = zone.local_candidates(wall)
        self.assertEqual(len(candidates), 2)
        self.assertEqual([c.utc.strftime("%H:%M") for c in candidates], ["05:30", "06:30"])
        chosen = zone.resolve_local(wall)  # zone policy = early
        self.assertEqual(chosen.utc.strftime("%Y-%m-%dT%H:%M"), "2026-11-01T05:30")
        self.assertEqual(chosen.offset_minutes, -240)
        self.assertEqual(chosen.abbr, "EDT")
        self.assertEqual(chosen.pass_label, "early")
        self.assertEqual(chosen.candidate_count, 2)

    def test_overlap_late_flag_selects_second_pass(self):
        zone = ZoneTable.from_dict("TZ/FallLate", {**FALL_TABLE, "overlap_policy": "late"})
        wall = datetime(2026, 11, 1, 1, 30)
        chosen = zone.resolve_local(wall)
        self.assertEqual(chosen.utc.strftime("%Y-%m-%dT%H:%M"), "2026-11-01T06:30")
        self.assertEqual(chosen.offset_minutes, -300)
        self.assertEqual(chosen.abbr, "EST")
        self.assertEqual(chosen.pass_label, "late")
        # Explicit per-call policy overrides the zone default.
        early = zone.resolve_local(wall, policy="early")
        self.assertEqual(early.utc.strftime("%H:%M"), "05:30")

    def test_overlap_early_and_late_render_to_different_shanghai_wall_times(self):
        fall = self.registry.get("TZ/Fall")
        sh = self.registry.get("TZ/Shanghai")
        wall = datetime(2026, 11, 1, 1, 30)
        early_utc = fall.resolve_local(wall, policy="early").utc
        late_utc = fall.resolve_local(wall, policy="late").utc
        early_sh, _ = sh.utc_to_wall(early_utc)
        late_sh, _ = sh.utc_to_wall(late_utc)
        self.assertEqual(early_sh.strftime("%Y-%m-%d %H:%M"), "2026-11-01 13:30")
        self.assertEqual(late_sh.strftime("%Y-%m-%d %H:%M"), "2026-11-01 14:30")

    def test_spring_forward_gap_raises(self):
        zone = self.registry.get("TZ/Fall")
        with self.assertRaises(LocalTimeGapError):
            zone.resolve_local(datetime(2026, 3, 8, 2, 30))

    def test_rule_selection_at_utc_transition(self):
        zone = self.registry.get("TZ/Fall")
        # Just before the fall-back transition: still EDT (-240).
        wall, rule = zone.utc_to_wall(parse_iso_instant("2026-11-01T05:59:59Z"))
        self.assertEqual(rule.abbr, "EDT")
        self.assertEqual(wall, datetime(2026, 11, 1, 1, 59, 59))
        # At/after 06:00Z: EST (-300), wall clock has rolled back to 01:00.
        wall, rule = zone.utc_to_wall(parse_iso_instant("2026-11-01T06:00:00Z"))
        self.assertEqual(rule.abbr, "EST")
        self.assertEqual(wall, datetime(2026, 11, 1, 1, 0, 0))

    def test_coerce_instant_accepts_z_string_and_local_mapping(self):
        self.assertEqual(
            coerce_instant("2026-10-15T08:00:00+08:00", self.registry),
            parse_iso_instant("2026-10-15T00:00:00Z"),
        )
        mapped = coerce_instant(
            {"local": "2026-10-15T08:00:00", "tz": "TZ/Shanghai"}, self.registry
        )
        self.assertEqual(mapped, parse_iso_instant("2026-10-15T00:00:00Z"))

    def test_unknown_zone_raises(self):
        with self.assertRaises(UnknownZoneError):
            self.registry.get("Mars/Phobos")

    def test_naive_iso_string_rejected_for_absolute_timestamp(self):
        with self.assertRaises(ValueError):
            parse_iso_instant("2026-10-15T08:00:00")

    def test_zone_table_rejects_bad_policy_and_empty_rules(self):
        with self.assertRaises(ValueError):
            ZoneTable("bad", [OffsetRule(parse_iso_instant("2020-01-01T00:00Z"), 0)],
                      overlap_policy="sideways")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ZoneTable("empty", [])


if __name__ == "__main__":
    unittest.main()
