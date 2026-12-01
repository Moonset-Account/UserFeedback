import unittest

from replay_export.codec import CoordinateCodec, decode_coordinates, encode_coordinates, rle_runs
from replay_export.model import GridSpec, VersionNode, VersionTree


class CodecTests(unittest.TestCase):
    def test_all_codecs_round_trip_ordered_path(self):
        cells = ((0, 0), (1, 0), (2, 1), (3, 1), (4, 2))
        grid = GridSpec(8, 4)
        for codec in CoordinateCodec:
            payload = encode_coordinates(cells, codec)
            decoded = decode_coordinates(payload, grid)
            if codec is CoordinateCodec.RLE:
                self.assertEqual(set(decoded), set(cells))
            else:
                self.assertEqual(decoded, cells)

    def test_rle_groups_horizontal_runs(self):
        runs = rle_runs(((2, 3), (0, 3), (1, 3), (5, 9)))
        self.assertEqual(runs, ((3, 0, 3), (9, 5, 1)))

    def test_delta_is_deterministic_and_rejects_bad_grid(self):
        payload = encode_coordinates(((1, 1), (2, 2)), CoordinateCodec.DELTA)
        self.assertEqual(decode_coordinates(payload), ((1, 1), (2, 2)))
        with self.assertRaises(ValueError):
            decode_coordinates(payload, GridSpec(1, 1))


class TreeValidationTests(unittest.TestCase):
    def test_missing_parent_and_cycle_are_rejected(self):
        grid = GridSpec(4, 4)
        with self.assertRaises(ValueError):
            VersionTree(
                grid,
                (
                    VersionNode("v0", None, None),
                    VersionNode("v1", "missing", None),
                ),
            )
        with self.assertRaises(ValueError):
            VersionTree(
                grid,
                (
                    VersionNode("v0", None, None),
                    VersionNode("v1", "v2", None),
                    VersionNode("v2", "v1", None),
                ),
            )

    def test_out_of_grid_operation_is_rejected(self):
        from replay_export.model import BrushOperation, Stroke

        with self.assertRaises(ValueError):
            VersionTree(
                GridSpec(2, 2),
                (
                    VersionNode("v0", None, None),
                    VersionNode(
                        "v1",
                        "v0",
                        BrushOperation("op", Stroke("s", "a", ((2, 0),))),
                    ),
                ),
            )


if __name__ == "__main__":
    unittest.main()
