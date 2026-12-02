"""End-to-end deployment scenarios required by the task statement.

These are deliberately adversarial in exactly the two ways the brief calls out:

1. ``LocalCancellationScenario`` — two adapters inside one layer partially or
   fully cancel, so per-adapter ranks overstate the layer's true rank, and the
   shared base must still reproduce the net difference.

2. ``OneDimensionalPerLayerTwoJointly`` — every layer individually has a
   one-dimensional difference, but the layers point in different directions so
   a shared slot set needs two columns.  A one-slot budget must be reported as
   a concrete shortfall naming the independent columns.

3. ``InterleavedAdapters`` — adapters are interleaved across layers and input
   columns are permuted, exercising ordering and label bookkeeping.
"""

import unittest
from fractions import Fraction

import adapter_packager as ap
from adapter_packager import (
        Adapter,
        InsufficientSlots,
        LayerSpec,
        SharedGroup,
        pack,
)

from tests._support import all_layers_equal


class LocalCancellationScenario(unittest.TestCase):
    def test_two_adapters_cancel_completely(self):
        positive = Adapter([[1], [2], [3]], [[1, 0, 2]], coefficient="5/2", label="pos")
        negative = Adapter([[1], [2], [3]], [[-2, 0, -4]], coefficient="5/4", label="neg")
        layer = LayerSpec("L", [positive, negative])
        # Each adapter alone has rank 1; together they are exactly zero.
        self.assertEqual(layer.target_rank(), 0)
        self.assertEqual(
                layer.target_difference(),
                [[Fraction(0)] * 3 for _ in range(3)],
        )
        bundle = pack([layer])
        self.assertEqual(bundle.total_slots, 0)
        inputs = [[1, 2], [3, 4], [5, 6]]
        all_layers_equal(bundle, [layer], inputs)

    def test_partial_cancellation_keeps_only_residual(self):
        # adapter 1 = u v1^T, adapter 2 = -u v1^T + 2 u v2^T; residual = 2 u v2^T
        u = [[1], [1], [0]]
        v1 = [[1, 2, 3]]
        v2 = [[0, 0, 1]]
        first = Adapter(u, v1, coefficient=1, label="first")
        second = Adapter(u, v1, coefficient=-1, label="cancel")
        third = Adapter(u, v2, coefficient=2, label="residual")
        layer = LayerSpec("L", [first, second, third])
        self.assertEqual(layer.target_rank(), 1)
        self.assertEqual(
                layer.target_difference(),
                [[0, 0, 2], [0, 0, 2], [0, 0, 0]],
        )
        bundle = pack([layer])
        self.assertEqual(bundle.total_slots, 1)
        all_layers_equal(bundle, [layer], [[1, 2], [3, 4], [5, 6]])

    def test_cancellation_across_two_layers_still_serves_each_layer(self):
        # Layer A cancels to zero; layer B keeps a nonzero residual.  Both share
        # a base whose dimension is driven solely by B.
        zero_layer = LayerSpec("A", [
                Adapter([[1], [0]], [[1, 1]]),
                Adapter([[1], [0]], [[-1, -1]]),
        ])
        nonzero_layer = LayerSpec("B", [Adapter([[0], [1]], [[1, -1]])])
        bundle = pack(
                [zero_layer, nonzero_layer],
                groups=[SharedGroup("g", ["A", "B"])],
        )
        self.assertEqual(bundle.group("g").dimension, 1)
        all_layers_equal(bundle, [zero_layer, nonzero_layer], [[1, 2], [3, 4]])


class OneDimensionalPerLayerTwoJointly(unittest.TestCase):
    def _rank_one_layers(self):
        # Each layer is rank 1, on orthogonal output axes with different input
        # profiles, so their shared span is exactly two-dimensional.
        layer_a = LayerSpec("A", [Adapter([[1], [0]], [[1, 2]] )])
        layer_b = LayerSpec("B", [Adapter([[0], [1]], [[3, 4]] )])
        return [layer_a, layer_b]

    def test_each_layer_rank_one_but_shared_needs_two(self):
        layers = self._rank_one_layers()
        self.assertEqual(layers[0].target_rank(), 1)
        self.assertEqual(layers[1].target_rank(), 1)
        self.assertEqual(ap.shared_dimension(layers), 2)
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        self.assertEqual(bundle.group("g").dimension, 2)
        self.assertEqual(bundle.total_slots, 2)
        all_layers_equal(bundle, layers, [[1, 2, 3], [4, 5, 6]])

    def test_one_slot_budget_reports_the_unfit_independent_column(self):
        layers = self._rank_one_layers()
        with self.assertRaises(InsufficientSlots) as caught:
            pack(layers, groups=[SharedGroup("g", ["A", "B"], slots=1)])
        diagnosis = caught.exception.diagnosis
        self.assertEqual(diagnosis.required_dimension, 2)
        self.assertEqual(diagnosis.slots, 1)
        # Source columns: A has 2 proportional columns (0 kept, 1 redundant);
        # B contributes source columns 2,3 with only 2 kept.  Column 2 is the
        # second independent direction and cannot fit alongside column 0.
        self.assertEqual([c.source_column for c in diagnosis.unfit_columns], [2])
        self.assertEqual(diagnosis.unfit_columns[0].label, "layer 'B' input column 0")
        self.assertEqual(
                diagnosis.unfit_columns[0].vector, (Fraction(0), Fraction(3)),
        )
        self.assertIn("need 2 independent slot(s)", str(caught.exception))
        self.assertIn("unfit", str(caught.exception))

    def test_same_direction_layers_collapse_to_one_slot(self):
        # If both layers are proportional, one slot suffices even though each is
        # individually rank 1.
        layer_a = LayerSpec("A", [Adapter([[1], [0]], [[1, 2]])])
        layer_b = LayerSpec("B", [Adapter([[1], [0]], [[3, 6]], coefficient="1/2")])
        self.assertEqual(ap.shared_dimension([layer_a, layer_b]), 1)
        bundle = pack([layer_a, layer_b], groups=[SharedGroup("g", ["A", "B"], slots=1)])
        self.assertEqual(bundle.group("g").dimension, 1)
        all_layers_equal(bundle, [layer_a, layer_b], [[1, 2], [3, 4]])


class InterleavedAdapters(unittest.TestCase):
    def test_interleaved_adapters_and_shared_group(self):
        # Layer X owns adapters ad1 and ad3; layer Y owns ad2, which is listed
        # second in construction order to mimic adapters interleaved across
        # layers.  Serving both from one base must still match the per-adapter
        # sums for each layer.
        ad1 = Adapter([[1, 0], [0, 1]], [[1, 2, -1], [0, 1, 1]], label="ad1")
        ad2 = Adapter([[1, 0], [0, 1]], [[1, 2, -1], [0, 1, 1]], coefficient="-1/2", label="ad2")
        ad3 = Adapter([[1, 0], [0, 1]], [[0, 1, 1], [5, 0, 0]], coefficient="2", label="ad3")
        layer_x = LayerSpec("X", [ad1, ad3])
        layer_y = LayerSpec("Y", [ad2])
        self.assertEqual(layer_y.target_rank(), 2)
        bundle = pack(
                [layer_x, layer_y],
                groups=[SharedGroup("g", ["X", "Y"])],
        )
        self.assertEqual(bundle.layer_order, ("X", "Y"))
        all_layers_equal(bundle, [layer_x, layer_y], [[1, 2], [3, 4], [5, 6]])

    def test_many_layers_one_group_load_order_is_stable(self):
        layers = [
                LayerSpec(f"L{index}", [Adapter([[1], [0]], [[index + 1, index + 2]])])
                for index in range(4)
        ]
        bundle = pack(layers, groups=[SharedGroup("g", [layer.name for layer in layers])])
        self.assertEqual(bundle.layer_order, tuple(layer.name for layer in layers))
        self.assertEqual(bundle.total_slots, 1)
        all_layers_equal(bundle, layers, [[1], [2]])


if __name__ == "__main__":
    unittest.main()
