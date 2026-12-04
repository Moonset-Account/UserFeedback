import unittest

import _bootstrap  # noqa: F401

import revlayer as rl
from revlayer.layer import ReversibleLayer
from revlayer.spec import DivisionSpec, LayerSpec
from revlayer.synthetic import make_sample, reference_forward, reference_inverse
import random


class TestFloorDivisionConvention(unittest.TestCase):
    def test_negative_uses_python_floor_and_nonnegative_remainder(self):
        spec = LayerSpec(
            name="neg-div",
            weight=((0, 0), (0, 0)),
            bias=(0, 0),
            divisions={0: 3, 1: 5},
        )
        layer = ReversibleLayer(spec)
        # left[0] = -7 -> -7 // 3 = -3, rem = 2 ; left[1] = -1 -> //5 = -1, rem=4
        result = layer.forward(((-7, -1), (100, 100)))
        cache = result.cache
        self.assertEqual(cache.remainders, (2, 4))
        self.assertEqual(result.output[1], (-3, -1))  # transformed left
        self.assertEqual(result.output[0], (100, 100))  # swapped right untouched
        restored = layer.inverse(result.output, cache)
        self.assertEqual(restored, ((-7, -1), (100, 100)))

    def test_remainder_invariant_for_random_signed_values(self):
        rng = random.Random(4242)
        for d in (2, 3, 4, 7, 16, 256):
            spec = LayerSpec(
                name=f"d{d}",
                weight=((0,),),
                bias=(0,),
                divisions=DivisionSpec.uniform((0,), d),
            )
            layer = ReversibleLayer(spec)
            for _ in range(200):
                a = rng.randint(-10**6, 10**6)
                result = layer.forward(((a,), (0,)))
                q = result.output[1][0]
                r = result.cache.remainders[0]
                self.assertEqual(r, a % d)
                self.assertEqual(q, a // d)
                self.assertTrue(0 <= r < d)
                self.assertEqual(q * d + r, a)
                self.assertEqual(layer.inverse(result.output, result.cache), ((a,), (0,)))


class TestLayerOrderAndSwap(unittest.TestCase):
    def test_operation_order_affects_result(self):
        # W maps right -> left with W[0][0]=1, b=0. left=2, right=5.
        # add: 2+5=7 ; divide component 0 by 3 -> q=2,r=1 ; swap ->
        # output = (right=(5,), transformed=(2,))
        spec = LayerSpec(
            name="order", weight=((1,),), bias=(0,), divisions={0: 3}
        )
        layer = ReversibleLayer(spec)
        out = layer.forward(((2,), (5,)))
        self.assertEqual(out.output, ((5,), (2,)))
        self.assertEqual(out.cache.remainders, (1,))
        self.assertEqual(out.cache.packed, rl.pack_remainders([1], 3))

    def test_no_division_layer_cache_is_empty(self):
        spec = LayerSpec(name="plain", weight=((2, -1), (0, 3)), bias=(1, -2))
        layer = ReversibleLayer(spec)
        pair = ((3, 4), (5, 6))
        result = layer.forward(pair)
        # added[0] = 3 + (2*5 - 1*6) + 1 = 8
        # added[1] = 4 + (0*5 + 3*6) - 2 = 20
        self.assertEqual(result.output, ((5, 6), (8, 20)))
        self.assertEqual(result.cache.packed, b"")
        self.assertEqual(result.cache.cache_bytes, 0)
        self.assertEqual(layer.inverse(result.output, result.cache), pair)

    def test_affine_with_negative_coefficients_and_bias(self):
        spec = LayerSpec(
            name="neg-affine",
            weight=((-2, 3), (4, -5)),
            bias=(-7, 11),
            divisions={0: 2, 1: 3},
        )
        layer = ReversibleLayer(spec)
        rng = random.Random(7)
        for _ in range(50):
            pair = make_sample(rng, 2, low=-30, high=30)
            result = layer.forward(pair)
            ref_out, ref_digits = reference_forward(spec, pair)
            self.assertEqual(result.output, ref_out)
            self.assertEqual(result.cache.remainders, ref_digits)
            restored = layer.inverse(result.output, result.cache.remainders)
            self.assertEqual(restored, pair)
            # Also via packed bytes alone.
            restored2 = layer.inverse_from_packed(result.output, result.cache.packed)
            self.assertEqual(restored2, pair)

    def test_random_pipeline_like_layers_vs_oracle(self):
        rng = random.Random(99)
        for trial in range(20):
            dim = rng.choice([1, 2, 3, 5])
            layers = []
            for li in range(rng.randint(1, 4)):
                w = tuple(tuple(rng.randint(-3, 3) for _ in range(dim)) for _ in range(dim))
                b = tuple(rng.randint(-9, 9) for _ in range(dim))
                divs = None
                if rng.random() < 0.7:
                    idxs = rng.sample(range(dim), rng.randint(1, dim))
                    if rng.random() < 0.5:
                        divs = {i: rng.choice([2, 3, 4, 5, 7]) for i in idxs}
                    else:
                        divs = DivisionSpec.uniform(idxs, rng.choice([2, 3, 5]))
                layers.append(LayerSpec(f"L{li}", w, b, divs))
            pair = make_sample(rng, dim, low=-50, high=50)
            current = pair
            caches = []
            for spec in layers:
                layer = ReversibleLayer(spec)
                res = layer.forward(current)
                ref_out, ref_digits = reference_forward(spec, current)
                self.assertEqual(res.output, ref_out)
                self.assertEqual(res.cache.remainders, ref_digits)
                caches.append((spec, res))
                current = res.output
            # Reverse in reverse order.
            for spec, res in reversed(caches):
                layer = ReversibleLayer(spec)
                current = layer.inverse(current, res.cache)
            self.assertEqual(current, pair)

    def test_large_integers_exact(self):
        d = 10 ** 80 + 3
        spec = LayerSpec(
            name="huge",
            weight=((1,),),
            bias=(0,),
            divisions={0: d},
        )
        layer = ReversibleLayer(spec)
        a = -(10 ** 200) + 12345
        pair = ((a,), (0,))
        res = layer.forward(pair)
        q, r = divmod(a, d)
        self.assertEqual(res.cache.remainders, (r,))
        self.assertEqual(res.output[1], (q,))
        self.assertEqual(layer.inverse(res.output, res.cache), pair)
        # packed round trip for the huge radix
        decoded = rl.unpack_remainders(res.cache.packed, 1, d)
        self.assertEqual(decoded.digits, (r,))


class TestShapeAndSpecValidation(unittest.TestCase):
    def test_shape_mismatch_raises(self):
        spec = LayerSpec(name="d2", weight=((1, 2), (3, 4)), bias=(0, 0))
        layer = ReversibleLayer(spec)
        with self.assertRaises(rl.ShapeError):
            layer.forward(((1,), (1, 2)))
        with self.assertRaises(rl.ShapeError):
            layer.forward(((1, 2), (1,)))
        with self.assertRaises(rl.ShapeError):
            layer.inverse(((1, 2), (1,)), ())

    def test_bad_specs(self):
        with self.assertRaises(rl.SpecError):
            LayerSpec(name="", weight=((1,),), bias=(0,))
        with self.assertRaises(rl.SpecError):
            LayerSpec(name="w", weight=((1, 2), (3,)), bias=(0, 0))
        with self.assertRaises(rl.SpecError):
            LayerSpec(name="b", weight=((1,),), bias=(0, 1))
        with self.assertRaises(rl.SpecError):
            LayerSpec(name="d", weight=((1, 2),), bias=(0,), divisions={0: 0})
        with self.assertRaises(rl.SpecError):
            LayerSpec(name="d", weight=((1,),), bias=(0,), divisions={1: 2})
        with self.assertRaises(rl.SpecError):
            DivisionSpec((1, 1), (2, 3))  # duplicate indices

    def test_inverse_remainder_count_mismatch(self):
        spec = LayerSpec(
            name="d",
            weight=((1, 0), (0, 1)),
            bias=(0, 0),
            divisions={0: 2, 1: 3},
        )
        layer = ReversibleLayer(spec)
        res = layer.forward(((1, 2), (0, 0)))
        self.assertEqual(res.cache.remainders, (1, 2))
        with self.assertRaises(rl.ShapeError):
            layer.inverse(res.output, [1])


class TestPartialInverse(unittest.TestCase):
    def test_partial_restoration_prefix(self):
        # Three divided components with radix 10, width 4 each -> 12 bits
        # -> 2 bytes. A one-byte truncation proves exactly the first two
        # digits (8 bits // 4).
        spec = LayerSpec(
            name="partial",
            weight=((1, 0, 0), (0, 1, 0), (0, 0, 1)),  # identity affine
            bias=(0, 0, 0),
            divisions={0: 10, 1: 10, 2: 10},
        )
        layer = ReversibleLayer(spec)
        # added = left = (123, 456, 789): remainders (3,6,9); quotients (12,45,78)
        res = layer.forward(((123, 456, 789), (0, 0, 0)))
        self.assertEqual(res.output[1], (12, 45, 78))
        self.assertEqual(len(res.cache.packed), 2)
        short = res.cache.packed[:1]
        decoded = rl.unpack_remainders(short, 3, 10)
        self.assertEqual(decoded.recovered, 2)
        self.assertEqual(decoded.digits, (3, 6))
        partial = layer.partial_inverse(res.output, decoded)
        self.assertEqual(partial.recovered_indices, (0, 1))
        self.assertEqual(partial.lost_indices, (2,))
        # Recovered components are fully restored: 12*10+3=123, 45*10+6=456;
        # the truncated third component stays None.
        self.assertEqual(partial.left[0], 123)
        self.assertEqual(partial.left[1], 456)
        self.assertIsNone(partial.left[2])
        self.assertEqual(partial.right, (0, 0, 0))
        self.assertFalse(partial.complete)

    def test_complete_decoded_gives_full_pair(self):
        spec = LayerSpec(
            name="partial-full",
            weight=((2,),),
            bias=(5,),
            divisions={0: 3},
        )
        layer = ReversibleLayer(spec)
        pair = ((-4,), (7,))  # added = -4 + 2*7 + 5 = 15 -> q5 r0
        res = layer.forward(pair)
        decoded = rl.unpack_remainders(res.cache.packed, 1, 3)
        partial = layer.partial_inverse(res.output, decoded)
        self.assertTrue(partial.complete)
        self.assertEqual(partial.left, (-4,))
        self.assertEqual(partial.right, (7,))


if __name__ == "__main__":
    unittest.main(verbosity=2)
