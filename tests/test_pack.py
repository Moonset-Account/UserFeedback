"""Packing tests: minimal dimension, sharing, load order, shortfall diagnosis."""

import unittest
from fractions import Fraction

import adapter_packager as ap
from adapter_packager import (
        Adapter,
        InsufficientSlots,
        LayerSpec,
        SharedGroup,
        pack,
        shared_dimension,
        diagnose_group,
)

from tests._support import all_layers_equal


def adapter_diagonal(rows, entry, coefficient=1, label=""):
    """A d x d adapter placing ``entry`` on the diagonal at ``rows``."""

    size = len(rows)
    a = [[1 if r == c else 0 for r in range(size)] for c in range(size)]
    b = [[0] * size for _ in range(size)]
    for index, target in enumerate(rows):
        b[index][target] = entry
    return Adapter(a, b, coefficient=coefficient, label=label)


class MinimalDimensionTest(unittest.TestCase):
    def test_single_layer_dimension_equals_its_rank(self):
        adapter = Adapter([[1, 0], [0, 1]], [[1], [1]], label="one")
        layer = LayerSpec("L", [adapter])
        self.assertEqual(shared_dimension([layer]), 1)
        bundle = pack([layer])
        self.assertEqual(bundle.total_slots, 1)
        self.assertEqual(bundle.group("shared").layers[0].rank, 1)

    def test_zero_difference_layer_needs_zero_slots(self):
        first = Adapter([[1], [2]], [[1, 0]])
        second = Adapter([[1], [2]], [[-3, 0]], coefficient="1/3")
        layer = LayerSpec("L", [first, second])
        self.assertEqual(layer.target_rank(), 0)
        self.assertEqual(shared_dimension([layer]), 0)
        bundle = pack([layer])
        self.assertEqual(bundle.total_slots, 0)
        loaded = ap.load_bundle(bundle)
        inputs = [[1, 2], [3, 4]]
        self.assertEqual(
                loaded.serve("L", inputs).matrix(),
                ap.reference_output([layer], "L", inputs),
        )

    def test_two_layers_each_rank_one_but_need_two_slots(self):
        # Each layer's own difference is one-dimensional, but the two
        # directions are different, so a shared base needs dimension two.
        layer_a = LayerSpec("A", [Adapter([[1], [0]], [[1, 1]])])
        layer_b = LayerSpec("B", [Adapter([[0], [1]], [[1, -1]])])
        self.assertEqual(layer_a.target_rank(), 1)
        self.assertEqual(layer_b.target_rank(), 1)
        self.assertEqual(shared_dimension([layer_a, layer_b]), 2)
        bundle = pack(
                [layer_a, layer_b],
                groups=[SharedGroup("shared", ["A", "B"])],
        )
        group = bundle.group("shared")
        self.assertEqual(group.dimension, 2)
        inputs = [[1, 2, 3], [4, 5, 6]]
        all_layers_equal(bundle, [layer_a, layer_b], inputs)

    def test_partial_cancellation_lowers_dimension(self):
        # Two adapters in one layer partially cancel: adapter1 contributes the
        # 2x2 identity, adapter2 subtracts e2e2^T, leaving only e1e1^T.
        adapter_one = Adapter([[1, 0], [0, 1]], [[1, 0], [0, 1]])
        adapter_two = Adapter([[1, 0], [0, 1]], [[0, 0], [0, -1]])
        layer_a = LayerSpec("A", [adapter_one, adapter_two])
        self.assertEqual(layer_a.target_rank(), 1)
        layer_b = LayerSpec("B", [Adapter([[1, 0], [0, 1]], [[1, 0], [0, 0]])])
        self.assertEqual(shared_dimension([layer_a, layer_b]), 1)
        bundle = pack([layer_a, layer_b], groups=[SharedGroup("g", ["A", "B"])])
        self.assertEqual(bundle.group("g").dimension, 1)
        all_layers_equal(bundle, [layer_a, layer_b], [[1, 2], [3, 4]])


class GroupDeclarationTest(unittest.TestCase):
    def test_independent_groups_get_separate_bases(self):
        layer_a = LayerSpec("A", [Adapter([[1], [0]], [[1, 2]])])
        layer_b = LayerSpec("B", [Adapter([[0], [1]], [[1, 2]])])
        bundle = pack(
                [layer_a, layer_b],
                groups=[
                        SharedGroup("g1", ["A"]),
                        SharedGroup("g2", ["B"]),
                ],
        )
        self.assertEqual(len(bundle.groups), 2)
        self.assertEqual(bundle.total_slots, 2)
        all_layers_equal(bundle, [layer_a, layer_b], [[1, 2], [3, 4]])

    def test_unlisted_layer_gets_own_group(self):
        layer_a = LayerSpec("A", [Adapter([[1], [0]], [[1, 2]])])
        layer_b = LayerSpec("B", [Adapter([[0], [1]], [[1, 2]])])
        bundle = pack([layer_a, layer_b], groups=[SharedGroup("g", ["A"])])
        self.assertEqual(set(g.name for g in bundle.groups), {"g", "B"})
        all_layers_equal(bundle, [layer_a, layer_b], [[1, 2], [3, 4]])

    def test_layer_in_two_groups_rejected(self):
        layers = [
                LayerSpec("A", [Adapter([[1]], [[1]])]),
                LayerSpec("B", [Adapter([[1]], [[1]])]),
        ]
        with self.assertRaises(ap.PackingError):
            pack(layers, groups=[
                    SharedGroup("g1", ["A", "B"]),
                    SharedGroup("g2", ["A"]),
            ])

    def test_uncertain_layer_reference_rejected(self):
        layers = [LayerSpec("A", [Adapter([[1]], [[1, 2]])])]
        with self.assertRaises(ap.PackingError):
            pack(layers, groups=[SharedGroup("g", ["A", "ghost"])])

    def test_unequal_width_layers_in_one_group_rejected(self):
        layers = [
                LayerSpec("A", [Adapter([[1], [0]], [[1, 2]])]),
                LayerSpec("B", [Adapter([[1]], [[1, 2]])]),
        ]
        with self.assertRaises(ap.PackingError):
            pack(layers, groups=[SharedGroup("g", ["A", "B"])])


class LoadOrderTest(unittest.TestCase):
    def test_groups_and_layers_keep_declared_order(self):
        layers = [
                LayerSpec("first", [Adapter([[1]], [[1, 2]])]),
                LayerSpec("second", [Adapter([[1]], [[1, 2]])]),
                LayerSpec("third", [Adapter([[1]], [[1, 2]])]),
        ]
        groups = [
                SharedGroup("g-early", ["first", "third"]),
                SharedGroup("g-late", ["second"]),
        ]
        bundle = pack(layers, groups=groups)
        loaded = ap.load_bundle(bundle)
        self.assertEqual(bundle.layer_order, ("first", "third", "second"))


class ShortfallTest(unittest.TestCase):
    def _two_independent_layers(self):
        # Two input columns per layer; only the first is independent because
        # each layer's two columns are proportional (1 vs 2 on the same axis).
        layer_a = LayerSpec("A", [Adapter([[1], [0]], [[1, 2]])])
        layer_b = LayerSpec("B", [Adapter([[0], [1]], [[1, 2]])])
        return [layer_a, layer_b]

    def test_shortfall_names_unfit_column_with_vector(self):
        layers = self._two_independent_layers()
        with self.assertRaises(InsufficientSlots) as caught:
            pack(layers, groups=[SharedGroup("g", ["A", "B"], slots=1)])
        diagnosis = caught.exception.diagnosis
        self.assertEqual(diagnosis.slots, 1)
        self.assertEqual(diagnosis.required_dimension, 2)
        self.assertEqual(diagnosis.short_by, 1)
        self.assertEqual(len(diagnosis.unfit_columns), 1)
        unfit = diagnosis.unfit_columns[0]
        # Source columns run 0,1 (layer A) then 2,3 (layer B); only 0 and 2
        # are independent, and the second of those is the one that cannot fit.
        self.assertEqual(unfit.source_column, 2)
        self.assertEqual(unfit.label, "layer 'B' input column 0")
        self.assertEqual(unfit.vector, (Fraction(0), Fraction(1)))
        self.assertIn("unfit", str(caught.exception))

    def test_global_slot_budget_applies(self):
        layers = self._two_independent_layers()
        with self.assertRaises(InsufficientSlots) as caught:
            pack(layers, slots=1)
        self.assertEqual(caught.exception.diagnosis.required_dimension, 2)

    def test_diagnose_group_does_not_raise(self):
        layers = self._two_independent_layers()
        self.assertIsNone(diagnose_group(layers, 2))
        diagnosis = diagnose_group(layers, 1)
        self.assertEqual(diagnosis.required_dimension, 2)
        self.assertEqual([c.source_column for c in diagnosis.unfit_columns], [2])

    def test_exact_budget_packs_successfully(self):
        layers = self._two_independent_layers()
        bundle = pack(layers, groups=[SharedGroup("g", ["A", "B"], slots=2)])
        self.assertEqual(bundle.group("g").dimension, 2)
        all_layers_equal(bundle, layers, [[1, 2], [3, 4]])
    def test_three_layers_three_directions_one_slot_names_two_unfit(self):
        layers = [
                LayerSpec("A", [Adapter([[1], [0], [0]], [[1, 2]])]),
                LayerSpec("B", [Adapter([[0], [1], [0]], [[1, 2]])]),
                LayerSpec("C", [Adapter([[0], [0], [1]], [[1, 2]])]),
        ]
        with self.assertRaises(InsufficientSlots) as caught:
            pack(layers, groups=[SharedGroup("g", ["A", "B", "C"], slots=1)])
        diagnosis = caught.exception.diagnosis
        self.assertEqual(diagnosis.required_dimension, 3)
        # Columns: A0,A1,B0,B1,C0,C1 with only A0,B0,C0 independent.
        self.assertEqual(
                [c.source_column for c in diagnosis.unfit_columns], [2, 4]
        )
        self.assertEqual(
                [c.label for c in diagnosis.unfit_columns],
                ["layer 'B' input column 0", "layer 'C' input column 0"],
        )


class BudgetPrecedenceTest(unittest.TestCase):
    def _layers(self, budget=None):
        return [
                LayerSpec("A", [Adapter([[1], [0]], [[1, 2]])], slot_budget=budget),
                LayerSpec("B", [Adapter([[0], [1]], [[1, 2]])], slot_budget=budget),
        ]

    def test_explicit_group_slots_beat_global(self):
        layers = self._layers()
        bundle = pack(
                layers,
                groups=[SharedGroup("g", ["A", "B"], slots=2)],
                slots=1,
        )
        self.assertEqual(bundle.group("g").dimension, 2)

    def test_per_layer_budget_used_when_group_and_global_absent(self):
        layers = self._layers(budget=1)
        with self.assertRaises(InsufficientSlots) as caught:
            pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        self.assertEqual(caught.exception.diagnosis.required_dimension, 2)

    def test_smallest_per_layer_budget_wins(self):
        layers = self._layers()
        layers[1] = LayerSpec("B", layers[1].adapters, slot_budget=1)
        layers[0] = LayerSpec("A", layers[0].adapters, slot_budget=2)
        with self.assertRaises(InsufficientSlots) as caught:
            pack(layers, groups=[SharedGroup("g", ["A", "B"])])
        self.assertEqual(caught.exception.diagnosis.slots, 1)

    def test_global_slots_applies_to_implicit_group(self):
        layers = self._layers()
        with self.assertRaises(InsufficientSlots):
            pack(layers, slots=1)

    def test_global_slots_applies_to_unlisted_layer(self):
        # A layer with no group declaration falls back to its own budget first,
        # then to the global budget.
        layer = LayerSpec("solo", [Adapter([[1, 0], [0, 1]], [[1, 0], [0, 1]])])
        with self.assertRaises(InsufficientSlots):
            pack([layer], groups=[], slots=1)


if __name__ == "__main__":
    unittest.main()
