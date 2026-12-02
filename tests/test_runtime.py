"""Serving tests: shared base reproduces stacked adapters exactly."""

import unittest
from fractions import Fraction

import adapter_packager as ap
from adapter_packager import Adapter, LayerSpec, SharedGroup, load_bundle, pack

from tests._support import all_layers_equal


def _batch(seed, rows=2, cols=3):
    return [[seed + r + c for c in range(cols)] for r in range(rows)]


class ServingEquivalenceTest(unittest.TestCase):
    def test_serve_matches_stacked_adapters_for_batch(self):
        layers = [
                LayerSpec("A", [
                        Adapter([[1, 0], [0, 1]], [[1, 0], [0, 2]]),
                        Adapter([[1, 0], [0, 1]], [[0, 1], [0, 0]], coefficient="1/2"),
                ]),
                LayerSpec("B", [Adapter([[1, 0], [0, 1]], [[1, 1], [0, 3]])]),
        ]
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        for seed in (1, 5, -3):
            all_layers_equal(bundle, layers, _batch(seed))

    def test_transposed_adapters_serve_correctly(self):
        # Transposed storage: A is r x d, B is n x r, contribution = A.T @ B.T.
        layers = [
                LayerSpec("A", [Adapter([[1, 3], [2, 4]], [[1, 1], [0, 2]], transpose="T")]),
                LayerSpec("B", [Adapter([[1, 0], [0, 1]], [[1, 0], [0, 1]])]),
        ]
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        inputs = [[1, 2], [3, 4]]
        all_layers_equal(bundle, layers, inputs)

    def test_fractional_coefficients_stay_exact(self):
        layers = [
                LayerSpec("L", [
                        Adapter([[1], [1]], [[1, 2]], coefficient="1/3"),
                        Adapter([[1], [2]], [[1, 3]], coefficient="-2/5"),
                ]),
        ]
        bundle = pack(layers)
        loaded = load_bundle(bundle)
        inputs = [[1, 2], [3, 4]]
        self.assertEqual(
                loaded.serve("L", inputs).matrix(),
                ap.reference_output(layers, "L", inputs),
        )

    def test_serving_does_not_mutate_loaded_state(self):
        layer = LayerSpec("L", [Adapter([[1, 0], [0, 1]], [[1, 0], [0, 1]])])
        bundle = pack([layer])
        loaded = load_bundle(bundle)
        first = loaded.serve("L", [[1], [1]]).matrix()
        second = loaded.serve("L", [[1], [1]]).matrix()
        self.assertEqual(first, second)
        self.assertEqual(first, [[Fraction(1)], [Fraction(1)]])

    def test_serving_accepts_rational_and_string_inputs(self):
        layer = LayerSpec("L", [Adapter([[1], [1]], [[1, 1]])])
        bundle = pack([layer])
        loaded = load_bundle(bundle)
        mixed = loaded.serve("L", [["1/2", 2], ["3/4", "1/5"]]).matrix()
        reference = ap.reference_output([layer], "L", [["1/2", 2], ["3/4", "1/5"]])
        self.assertEqual(mixed, reference)


class BatchAndIntrospectionTest(unittest.TestCase):
    def test_serve_batch_covers_every_layer(self):
        layers = [
                LayerSpec("A", [Adapter([[1], [0]], [[1, 2]])]),
                LayerSpec("B", [Adapter([[0], [1]], [[1, 2]])]),
        ]
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        loaded = load_bundle(bundle)
        outputs = loaded.serve_batch([[1, 2], [3, 4]])
        self.assertEqual(set(outputs), {"A", "B"})
        for name in ("A", "B"):
            self.assertEqual(
                    outputs[name].matrix(),
                    ap.reference_output(layers, name, [[1, 2], [3, 4]]),
            )

    def test_load_order_starts_with_group_then_its_layers(self):
        layers = [
                LayerSpec("A", [Adapter([[1]], [[1, 2]])]),
                LayerSpec("B", [Adapter([[1]], [[1, 2]])]),
        ]
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        loaded = load_bundle(bundle)
        self.assertEqual(
                loaded.load_order,
                (("group", "g", 1), ("layer", "A", 2), ("layer", "B", 2)),
        )

    def test_output_reports_slot_count(self):
        layer = LayerSpec("L", [Adapter([[1, 0], [0, 1]], [[1, 0], [0, 1]])])
        bundle = pack([layer])
        output = load_bundle(bundle).serve("L", [[1], [1]])
        self.assertEqual(output.slots, 2)
        self.assertEqual(output.group, "shared")

    def test_wrong_input_shape_rejected(self):
        layer = LayerSpec("L", [Adapter([[1, 0], [0, 1]], [[1, 0], [0, 1]])])
        bundle = pack([layer])
        with self.assertRaises(ValueError):
            load_bundle(bundle).serve("L", [[1], [2], [3]])

    def test_unknown_layer_raises(self):
        layer = LayerSpec("L", [Adapter([[1]], [[1, 2]])])
        bundle = pack([layer])
        with self.assertRaises(KeyError):
            load_bundle(bundle).serve("ghost", [[1, 2]])


if __name__ == "__main__":
    unittest.main()
