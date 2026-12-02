"""Bundle encoding tests: lossless rational round-trip and layout order."""

import json
import unittest

import adapter_packager as ap
from adapter_packager import Adapter, LayerSpec, SharedGroup, pack


def _sample_layers():
    return [
            LayerSpec("A", [
                    Adapter([[1], [2]], [[1, 0]], coefficient="1/3"),
                    Adapter([[1], [2]], [[-3, 0]], coefficient="1/9"),
            ]),
            LayerSpec("B", [Adapter([[1, 0], [0, 1]], [[1, 0], [0, 1]], coefficient="5/7")]),
    ]


class CodecRoundTripTest(unittest.TestCase):
    def test_round_trip_preserves_values_and_structure(self):
        layers = _sample_layers()
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        text = ap.bundle_to_json(bundle)
        decoded = ap.bundle_from_json(text)
        self.assertEqual(decoded.total_slots, bundle.total_slots)
        self.assertEqual(decoded.layer_order, bundle.layer_order)
        for original, copy in zip(bundle.groups, decoded.groups):
            self.assertEqual(original.base_columns, copy.base_columns)
            for left, right in zip(original.layers, copy.layers):
                self.assertEqual(left.slot_coefficients, right.slot_coefficients)

    def test_round_trip_serves_identically(self):
        layers = _sample_layers()
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        decoded = ap.bundle_from_json(ap.bundle_to_json(bundle))
        inputs = [[1, 2, 3], [4, 5, 6]]
        for name in decoded.layer_order:
            self.assertEqual(
                    ap.load_bundle(decoded).serve(name, inputs).matrix(),
                    ap.reference_output(layers, name, inputs),
            )

    def test_json_uses_canonical_rational_strings(self):
        layers = _sample_layers()
        bundle = pack(layers)
        payload = json.loads(ap.bundle_to_json(bundle))
        encoded = payload["groups"][0]["layers"][0]["coefficients"]
        self.assertTrue(all(isinstance(v, str) for row in encoded for v in row))

    def test_group_precedes_its_layers_in_encoding(self):
        layers = _sample_layers()
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        payload = ap.bundle_to_dict(bundle)
        group = payload["groups"][0]
        self.assertEqual(group["name"], "g")
        self.assertEqual([layer["name"] for layer in group["layers"]], ["A", "B"])
        self.assertEqual(group["dimension"], bundle.group("g").dimension)

    def test_rejects_wrong_format(self):
        payload = ap.bundle_to_dict(pack(_sample_layers()))
        payload["format"] = "something-else"
        with self.assertRaises(ValueError):
            ap.bundle_from_dict(payload)

    def test_rejects_coefficient_row_count_mismatch(self):
        layers = _sample_layers()
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        payload = ap.bundle_to_dict(bundle)
        payload["groups"][0]["layers"][0]["coefficients"].append(["0", "0"])
        with self.assertRaises(ValueError):
            ap.bundle_from_dict(payload)

    def test_zero_dimension_bundle_round_trips(self):
        layers = [
                LayerSpec("A", [
                        Adapter([[1], [2]], [[1, 0]]),
                        Adapter([[1], [2]], [[-3, 0]], coefficient="1/3"),
                ]),
        ]
        bundle = pack(layers)
        self.assertEqual(bundle.total_slots, 0)
        decoded = ap.bundle_from_json(ap.bundle_to_json(bundle))
        self.assertEqual(decoded.total_slots, 0)
        inputs = [[1, 2], [3, 4]]
        self.assertEqual(
                ap.load_bundle(decoded).serve("A", inputs).matrix(),
                ap.reference_output(layers, "A", inputs),
        )


if __name__ == "__main__":
    unittest.main()
