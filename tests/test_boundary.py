"""Boundary and interleaving property tests with local synthetic data.

Covers:
* randomized multi-layer pipelines with random division configs (including
  divisor 1 and mixed radices), signed and arbitrary-precision integers;
* random per-sample pause / toggle / advance schedules followed by full
  layer-by-layer restoration;
* every byte cut of every packed batch buffer against an oracle prefix;
* non-square (rectangular) half widths with the swap/transpose contract;
* explicit all-negative activation flow.
"""
import random
import unittest

import _bootstrap  # noqa: F401

import revlayer as rl
from revlayer.synthetic import make_sample


class TestRandomizedInterleavedSweep(unittest.TestCase):
    SEED = 20261205

    def test_random_schedules_restore_and_truncate_prefixes(self):
        rng = random.Random(self.SEED)
        for trial in range(40):
            dim = rng.choice([1, 2, 3, 4, 6])
            n_layers = rng.randint(1, 4)
            specs = []
            for li in range(n_layers):
                weight = tuple(
                    tuple(rng.randint(-3, 3) for _ in range(dim))
                    for _ in range(dim)
                )
                bias = tuple(rng.randint(-10, 10) for _ in range(dim))
                divisions = None
                if rng.random() < 0.85:
                    idxs = rng.sample(range(dim), rng.randint(1, dim))
                    if rng.random() < 0.5:
                        divisions = {
                            i: rng.choice([1, 2, 3, 5, 7, 13]) for i in idxs
                        }
                    else:
                        divisions = rl.DivisionSpec.uniform(
                            idxs, rng.choice([1, 2, 2, 3, 7])
                        )
                specs.append(rl.LayerSpec(f"L{li}", weight, bias, divisions))

            n_samples = rng.randint(1, 5)
            rt = rl.BatchRuntime(specs)
            originals: dict[str, tuple[tuple[int, ...], tuple[int, ...]]] = {}
            for k in range(n_samples):
                sid = f"s{k}"
                if trial % 7 == 0 and k == 0:
                    pair = make_sample(rng, dim, large=True)
                else:
                    pair = make_sample(rng, dim, low=-100, high=100)
                originals[sid] = pair
                rt.add(sid, pair[0], pair[1])

            # Random pause state before scheduling.
            for sid in originals:
                if rng.random() < 0.35:
                    rt.pause(sid)

            # Random interleaved forward actions.
            ids = list(originals)
            for _ in range(n_layers + 3):
                action = rng.random()
                if action < 0.45:
                    rt.step()
                elif action < 0.8:
                    sid = rng.choice(ids)
                    state = rt.samples[sid]
                    remaining = n_layers - state.depth
                    if not state.paused and remaining > 0:
                        rt.advance(sid, layers=rng.randint(1, remaining))
                else:
                    sid = rng.choice(ids)
                    rt.set_paused(sid, not rt.samples[sid].paused)

            # Everyone must be restorable to its original activation.
            rt.resume_all()
            rt.run_all()
            self.assertEqual(
                rt.runtime_report().depths,
                {sid: n_layers for sid in ids},
                f"trial {trial}: not all samples finished",
            )
            for sid, pair in originals.items():
                self.assertTrue(rt.verify_roundtrip(sid), f"trial {trial} sid {sid}")
                self.assertEqual(
                    (rt.samples[sid].original_left, rt.samples[sid].original_right),
                    pair,
                )

            # Cache bytes accounting invariant.
            report = rt.runtime_report()
            for li, layer in enumerate(specs):
                per_sample = report.layer_cache_bytes[li]
                for sid, nbytes in per_sample.items():
                    rec = rt.samples[sid].records[li]
                    self.assertEqual(nbytes, rec.cache_bytes)
                    expected_len = len(rl.pack_remainders(rec.remainders, layer.divisors)) \
                        if rec.remainders else 0
                    self.assertEqual(nbytes, expected_len)

            # Every byte cut of every layer buffer: provable prefix only.
            bundle = rt.cache_bundle()
            self.assertEqual(bundle.total_bytes(), report.grand_cache_bytes)
            for li, buf in bundle.items():
                truth = {
                    e.sample_id: rt.samples[e.sample_id].records[li].remainders
                    for e in buf.entries
                }
                for cut in range(len(buf.data) + 1):
                    truncated = buf.data[:cut]
                    for entry in buf.entries:
                        res = buf.decode(entry, data=truncated)
                        self.assertEqual(
                            res.digits, truth[entry.sample_id][: res.recovered],
                            f"trial {trial} li {li} cut {cut} {entry.sample_id}",
                        )
                        if res.truncated:
                            with self.assertRaises(rl.TruncatedCacheError):
                                buf.decode(entry, data=truncated, strict=True)
                        else:
                            self.assertEqual(res.digits, truth[entry.sample_id])


class TestNegativeAndRectangular(unittest.TestCase):
    def test_all_negative_activations_end_to_end(self):
        specs = [
            rl.LayerSpec(
                "neg0",
                weight=((-1, 2), (3, -4)),
                bias=(-5, 6),
                divisions={0: 3, 1: 7},
            ),
            rl.LayerSpec(
                "neg1",
                weight=((2, -2), (-3, 3)),
                bias=(1, -1),
                divisions=rl.DivisionSpec.uniform((0, 1), 2),
            ),
        ]
        rt = rl.BatchRuntime(specs)
        rt.add("neg", (-10**9, -7), (-3, -10**6))
        rt.run_all()
        # Spot-check the floor convention on the first layer's first component.
        rec0 = rt.samples["neg"].records[0]
        # added0 = -1e9 + ((-1)*(-3) + 2*(-1e6)) + (-5)
        added0 = -10**9 + (3 - 2 * 10**6) - 5
        q, r = divmod(added0, 3)
        self.assertEqual(rec0.remainders[0], r)
        self.assertEqual(rec0.output_right[0], q)
        trail = rt.restore("neg")
        self.assertEqual(len(trail), 2)
        self.assertTrue(rt.verify_roundtrip("neg"))

    def test_rectangular_single_layer_swap(self):
        # left_dim=2, right_dim=3: affine maps the 3-vector right into a
        # 2-vector added to left; after swap output halves have lengths 3,2.
        spec = rl.LayerSpec(
            "rect",
            weight=((1, 2, 3), (4, 5, 6)),
            bias=(10, 20),
            divisions={0: 4},
        )
        layer = rl.ReversibleLayer(spec)
        pair = ((1, 2), (3, 4, 5))
        result = layer.forward(pair)
        self.assertEqual(len(result.output[0]), 3)  # swapped original right
        self.assertEqual(len(result.output[1]), 2)  # transformed left
        self.assertEqual(layer.inverse(result.output, result.cache), pair)

    def test_rectangular_two_layer_chain_uses_transposed_dims(self):
        # L0: left=2, right=3 -> output pair lengths (3, 2).
        # L1 must therefore declare left_dim=3, right_dim=2 (swap contract).
        l0 = rl.LayerSpec(
            "r0", weight=((1, 0, 1), (0, 1, -1)), bias=(1, -1), divisions={1: 3}
        )
        l1 = rl.LayerSpec(
            "r1", weight=((1, 1), (-1, 0), (0, 2)), bias=(0, 1, -2), divisions={0: 5}
        )
        rt = rl.BatchRuntime([l0, l1])
        pair = ((-7, 4), (2, -3, 5))
        rt.add("rect", pair[0], pair[1])
        rt.run_all()
        self.assertTrue(rt.verify_roundtrip("rect"))
        # Layer-by-layer trail matches recorded inputs.
        rt2 = rl.BatchRuntime([l0, l1])
        rt2.add("rect", pair[0], pair[1])
        rt2.run_all()
        report = rt2.activation_report()["rect"]
        restored_trail = rt2.restore("rect")
        self.assertEqual(restored_trail[0], report["layer_inputs"][1])
        self.assertEqual(restored_trail[1], report["layer_inputs"][0])


class TestPackingDeterminism(unittest.TestCase):
    def test_pack_is_deterministic_and_order_sensitive(self):
        digits = [2, 0, 1, 4]
        a = rl.pack_remainders(digits, 7)
        b = rl.pack_remainders(list(digits), 7)
        self.assertEqual(a, b)
        self.assertNotEqual(a, rl.pack_remainders([4, 1, 0, 2], 7))


if __name__ == "__main__":
    unittest.main(verbosity=2)
