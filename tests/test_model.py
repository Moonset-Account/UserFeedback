"""Basic geometry and layout checks."""

import unittest

from block_planner import (
    DriveGeometry,
    DriveMap,
    GeometryError,
    Remap,
    candidate_tracks,
    make_request,
    required_blocks,
)


def geo(**kw):
    base = dict(tabs_per_track=4, tracks_per_layer=8, spare_tracks_per_layer=2)
    base.update(kw)
    return DriveGeometry(**base)


class GeometryTests(unittest.TestCase):
    def test_ids_are_global_across_layers(self):
        g = geo()
        # stride = 8 logical + 2 spare tracks per layer
        self.assertEqual(g.stride, 10)
        self.assertEqual(g.total_tracks, 20)
        self.assertEqual(g.total_blocks, 64)
        self.assertEqual(g.layer_of_track(0), 0)
        self.assertEqual(g.layer_of_track(9), 0)
        self.assertEqual(g.layer_of_track(10), 1)
        self.assertEqual(g.layer_of_track(19), 1)

    def test_logical_and_spare_extents(self):
        g = geo()
        self.assertEqual((g.logical_start(0), g.logical_end(0)), (0, 8))
        self.assertEqual((g.spare_start(0), g.spare_end(0)), (8, 10))
        self.assertEqual((g.logical_start(1), g.logical_end(1)), (10, 18))
        self.assertEqual((g.spare_start(1), g.spare_end(1)), (18, 20))

    def test_block_layer_is_per_layer_block_count(self):
        g = geo()
        self.assertEqual(g.layer_of_block(0), 0)
        self.assertEqual(g.layer_of_block(31), 0)
        self.assertEqual(g.layer_of_block(32), 1)
        self.assertEqual(g.layer_of_block(63), 1)

    def test_rejects_non_positive_geometry(self):
        for kwargs in (
            dict(tabs_per_track=0, tracks_per_layer=8),
            dict(tabs_per_track=4, tracks_per_layer=0),
            dict(tabs_per_track=4, tracks_per_layer=8, layers=3),
            dict(tabs_per_track=4, tracks_per_layer=8, spare_tracks_per_layer=-1),
        ):
            with self.assertRaises(GeometryError):
                DriveGeometry(**kwargs)

    def test_rejects_bad_direction_mode(self):
        with self.assertRaises(GeometryError):
            DriveGeometry(
                tabs_per_track=4,
                tracks_per_layer=8,
                layer_direction=("same_direction", "diagonal"),
            )

    def test_track_bounds(self):
        g = geo()
        with self.assertRaises(GeometryError):
            g.layer_of_track(20)
        with self.assertRaises(GeometryError):
            g.layer_of_track(-1)

    def test_spare_defaults_to_zero(self):
        g = DriveGeometry(tabs_per_track=4, tracks_per_layer=8)
        self.assertEqual(g.spare_tracks_per_layer, 0)
        self.assertEqual(g.total_tracks, 16)


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.map = DriveMap(geometry=geo(), zone_width=2)

    def test_identity_mapping(self):
        # 4 tabs/track, zone_width 2 -> each band spans 8 blocks, 2 tracks.
        self.assertEqual(self.map.bands, 8)
        self.assertEqual(self.map.blocks_per_band, 8)
        self.assertEqual(self.map.resolve_block(0), (0, 0))
        self.assertEqual(self.map.resolve_block(3), (0, 3))
        self.assertEqual(self.map.resolve_block(4), (1, 0))
        self.assertEqual(self.map.resolve_block(7), (1, 3))
        self.assertEqual(self.map.resolve_block(8), (2, 0))
        self.assertEqual(self.map.resolve_block(31), (7, 3))
        # layer 1 starts at physical track 10
        self.assertEqual(self.map.resolve_block(32), (10, 0))
        self.assertEqual(self.map.resolve_block(63), (17, 3))

    def test_sector_is_local_to_track(self):
        for block in range(64):
            _track, sector = self.map.resolve_block(block)
            self.assertTrue(0 <= sector < 4)

    def test_band_of_block(self):
        self.assertEqual(self.map.band_of_block(0), 0)
        self.assertEqual(self.map.band_of_block(7), 0)
        self.assertEqual(self.map.band_of_block(8), 1)
        self.assertEqual(self.map.band_of_block(32), 4)
        self.assertEqual(self.map.band_of_block(63), 7)

    def test_remap_into_spare_area(self):
        remap = Remap(band=1, physical_start=18, note="bad zone relocated")
        remapped = DriveMap(geometry=geo(), zone_width=2, remaps={1: remap})
        self.assertTrue(remapped.is_remapped(1))
        self.assertEqual(remapped.resolve_block(8), (18, 0))
        self.assertEqual(remapped.resolve_block(11), (18, 3))
        self.assertEqual(remapped.resolve_block(12), (19, 0))
        self.assertEqual(remapped.resolve_block(15), (19, 3))
        self.assertEqual(remapped.layer_of_block(8), 1)
        # untouched bands keep home placement
        self.assertEqual(remapped.resolve_block(0), (0, 0))
        self.assertEqual(remapped.resolve_block(16), (4, 0))

    def test_remap_may_stay_on_own_layer_spare(self):
        remapped = DriveMap(
            geometry=geo(), zone_width=2, remaps={1: Remap(band=1, physical_start=8)}
        )
        self.assertEqual(remapped.resolve_block(8), (8, 0))
        self.assertEqual(remapped.layer_of_block(8), 0)

    def test_remap_cannot_overlap_live_band(self):
        with self.assertRaises(GeometryError):
            DriveMap(geometry=geo(), zone_width=2, remaps={0: Remap(band=0, physical_start=2)})

    def test_remap_cannot_leave_media(self):
        with self.assertRaises(GeometryError):
            DriveMap(geometry=geo(), zone_width=2, remaps={0: Remap(band=0, physical_start=19)})

    def test_remap_cannot_straddle_layer_gap(self):
        with self.assertRaises(GeometryError):
            DriveMap(geometry=geo(), zone_width=2, remaps={3: Remap(band=3, physical_start=9)})

    def test_remaps_cannot_overlap_each_other(self):
        with self.assertRaises(GeometryError):
            DriveMap(
                geometry=geo(),
                zone_width=2,
                remaps={0: Remap(band=0, physical_start=8), 1: Remap(band=1, physical_start=8)},
            )

    def test_remap_key_must_match_band(self):
        with self.assertRaises(GeometryError):
            DriveMap(geometry=geo(), zone_width=2, remaps={1: Remap(band=0, physical_start=8)})

    def test_zone_width_must_divide_tracks(self):
        with self.assertRaises(GeometryError):
            DriveMap(geometry=geo(), zone_width=3)

    def test_validated_map_has_no_layout_issues(self):
        self.assertEqual(DriveMap(geometry=geo(), zone_width=2).layout_issues(), ())

    def test_layout_issues_detects_post_construction_tampering(self):
        drive_map = DriveMap(geometry=geo(), zone_width=2)
        # Bypass the frozen dataclass to simulate a hand-built overlapping map.
        object.__setattr__(drive_map, "remaps", {1: Remap(band=1, physical_start=1)})
        issues = drive_map.layout_issues()
        self.assertTrue(issues)
        self.assertIn("physical track", issues[0])

    def test_required_blocks_and_candidate_tracks(self):
        requests = [make_request("a", [0, 1]), make_request("b", [1, 4]), make_request("c", [4])]
        self.assertEqual(required_blocks(requests), (0, 1, 4))
        self.assertEqual(candidate_tracks((0, 1, 4), self.map), (0, 1))


if __name__ == "__main__":
    unittest.main()
