import unittest

import _bootstrap  # noqa: F401

import revlayer as rl
from revlayer.synthetic import build_demo_layers, make_batch


def build_interleaved_runtime():
    """3 layers, 4 samples with a deliberate pause/reorder schedule.

    Schedule (depths after forward phase):
      s0: paused at start -> stays depth 0 until resumed and advanced to 3
      s1: runs via step to depth 1, then paused; global step advances s2,s3
      s2: runs to depth 2 (never paused)
      s3: runs to depth 3 (never paused)
    Then batch is reordered to [s3, s2, s0, s1].
    """
    layers = build_demo_layers(seed=11, dim=4)
    rt = rl.BatchRuntime(layers)
    batch = make_batch(seed=22, n_samples=4, dim=4, large_indices=(3,))
    rt.add_batch([(sid, l, rr) for sid, (l, rr) in batch])

    # Pause s0 before any forward step.
    rt.pause("s0")
    # Global step: s1, s2, s3 each advance one layer; s0 skipped.
    advanced = rt.step()
    self_assert = None
    assert set(advanced) == {"s1", "s2", "s3"}, advanced
    assert rt.samples["s0"].depth == 0
    assert rt.samples["s1"].depth == 1
    assert rt.samples["s2"].depth == 1
    assert rt.samples["s3"].depth == 1

    # Pause s1; next global step advances only s2 and s3 to depth 2.
    rt.pause("s1")
    advanced = rt.step()
    assert set(advanced) == {"s2", "s3"}, advanced
    assert rt.samples["s1"].depth == 1
    assert rt.samples["s2"].depth == 2
    assert rt.samples["s3"].depth == 2

    # Resume s0 and push it all the way through; push s3 to completion.
    rt.resume("s0")
    rt.advance("s0")
    rt.advance("s3")
    assert rt.samples["s0"].depth == 3
    assert rt.samples["s3"].depth == 3
    # s1 remains paused at depth 1; s2 at depth 2.

    # Re-batch in a new order.
    rt.reorder(["s3", "s2", "s0", "s1"])
    return rt, batch, layers


class TestPauseAndReorder(unittest.TestCase):
    def test_pause_gates_global_step_and_explicit_advance(self):
        rt, _, _ = build_interleaved_runtime()
        # s1 is paused at depth 1; explicit advance must refuse unless force.
        with self.assertRaises(rl.PausedSampleError):
            rt.advance("s1")
        self.assertEqual(rt.samples["s1"].depth, 1)
        rt.advance("s1", force=True)
        self.assertEqual(rt.samples["s1"].depth, 3)
        # Unknown sample.
        with self.assertRaises(rl.UnknownSampleError):
            rt.pause("nope")

    def test_reorder_validation(self):
        rt = rl.BatchRuntime(build_demo_layers(seed=1, dim=2))
        rt.add("a", (1, 2), (3, 4))
        rt.add("b", (5, 6), (7, 8))
        rt.reorder(["b", "a"])
        self.assertEqual(rt.current_order(), ("b", "a"))
        with self.assertRaises(rl.ReorderError):
            rt.reorder(["a"])                       # missing b
        with self.assertRaises(rl.ReorderError):
            rt.reorder(["a", "a"])                   # duplicate
        with self.assertRaises(rl.ReorderError):
            rt.reorder(["a", "c"])                   # extra

    def test_add_duplicate_and_shape(self):
        rt = rl.BatchRuntime(build_demo_layers(seed=1, dim=2))
        rt.add("a", (1, 2), (3, 4))
        with self.assertRaises(rl.SampleExistsError):
            rt.add("a", (1, 2), (3, 4))
        with self.assertRaises(rl.ShapeError):
            rt.add("b", (1,), (3, 4))


class TestReverseLayerByLayer(unittest.TestCase):
    def test_interleaved_depths_restore_to_originals(self):
        rt, batch, layers = build_interleaved_runtime()
        originals = {sid: pair for sid, pair in batch}

        # Restore each sample layer by layer from its own checkpoint depth.
        for sid, (orig_l, orig_r) in originals.items():
            state = rt.samples[sid]
            start_depth = state.depth
            trail = rt.restore(sid, to_depth=0)
            # Number of returned pairs equals layers undone.
            self.assertEqual(len(trail), start_depth)
            self.assertEqual(state.depth, 0)
            self.assertEqual((tuple(state.left), tuple(state.right)), (orig_l, orig_r))
            # The last restored pair (after undoing layer 0) is the original.
            self.assertEqual(trail[-1], (orig_l, orig_r))

    def test_reverse_trajectory_matches_recorded_layer_inputs(self):
        rt, _, _ = build_interleaved_runtime()
        report = rt.activation_report()
        for sid in rt.current_order():
            state = rt.samples[sid]
            depth = state.depth
            # Walk backwards one step at a time; each restored pair must equal
            # the recorded input activation of the layer just undone.
            for li in range(depth - 1, -1, -1):
                restored = rt.reverse_step(sid)
                expected_input = report[sid]["layer_inputs"][li]
                self.assertEqual(restored, expected_input, (sid, li))
                self.assertEqual(rt.samples[sid].depth, li)
            self.assertEqual(rt.samples[sid].depth, 0)

    def test_reverse_at_depth_zero_raises(self):
        rt = rl.BatchRuntime(build_demo_layers(seed=3, dim=2))
        rt.add("a", (1, 2), (3, 4))
        with self.assertRaises(rl.SampleError):
            rt.reverse_step("a")

    def test_restore_all_respects_all_depths(self):
        rt, _, _ = build_interleaved_runtime()
        result = rt.restore_all(to_depth=0)
        self.assertEqual(set(result), {"s0", "s1", "s2", "s3"})
        for sid, trail in result.items():
            self.assertEqual(rt.samples[sid].depth, 0)
            self.assertEqual(len(trail), len(rt.layers) if sid in ("s0", "s3") else (
                1 if sid == "s1" else 2))

    def test_forward_after_restore_reproduces_same_cache(self):
        rt, _, _ = build_interleaved_runtime()
        before = {
            sid: {li: c.packed for li, c in rt.samples[sid].records.items()}
            for sid in rt.order
        }
        rt.restore_all(to_depth=0)
        rt.run_all()  # s1 was paused at construction schedule? it was paused
        # NOTE: s1 remains paused in this fixture, so run_all skips it;
        # resume and advance everyone explicitly.
        rt.resume_all()
        rt.run_all()
        for sid in rt.order:
            for li, blob in before[sid].items():
                self.assertEqual(rt.samples[sid].records[li].packed, blob, (sid, li))


class TestReportsAndCacheBytes(unittest.TestCase):
    def test_layer_summary_provides_activations_and_bytes(self):
        rt, batch, layers = build_interleaved_runtime()
        summary = rt.layer_summary()
        self.assertEqual([s["layer_index"] for s in summary], [0, 1, 2])

        # Layer 0 was crossed by all four samples (in reordered order).
        l0 = summary[0]
        self.assertEqual([e["sample_id"] for e in l0["samples"]], ["s3", "s2", "s0", "s1"])
        for entry in l0["samples"]:
            self.assertEqual(
                entry["cache_bytes"], len(entry["cache_blob"])
            )
            self.assertIsInstance(entry["original_activation"], tuple)
            self.assertEqual(len(entry["original_activation"]), 2)
            # Original activation of layer 0 is the registered sample pair.
            sid = entry["sample_id"]
            self.assertEqual(entry["original_activation"], dict(batch)[sid])

        # Layer 1: only samples at depth >= 2 at snapshot time: s2, s3.
        # (s0 advanced to 3 AFTER... wait s0 did advance through all layers,
        #  so s0 also has record 1 and 2! Let's recompute: schedule resumes s0
        #  then advance("s0") -> depth 3, so s0 has records 0,1,2. s3 too.
        #  s2 depth 2 -> records 0,1. s1 depth 1 -> record 0 only.)
        l1_ids = [e["sample_id"] for e in summary[1]["samples"]]
        self.assertEqual(l1_ids, ["s3", "s2", "s0"])
        l2_ids = [e["sample_id"] for e in summary[2]["samples"]]
        self.assertEqual(l2_ids, ["s3", "s0"])

        # Byte totals equal sum of per-record lengths and buffer lengths.
        byte_report = rt.cache_byte_report()
        bundle = rt.cache_bundle()
        for li, layer in enumerate(layers):
            total_report = sum(byte_report[li].values())
            total_summary = summary[li]["cache_bytes_total"]
            self.assertEqual(total_report, total_summary)
            if li in bundle.buffers:
                self.assertEqual(len(bundle.buffers[li].data), total_report)
        self.assertEqual(bundle.total_bytes(), rt.runtime_report().grand_cache_bytes)

    def test_cache_byte_values_match_packed_format(self):
        rt = rl.BatchRuntime(build_demo_layers(seed=5, dim=4))
        rt.add("a", (1, 2, 3, 4), (-1, -2, -3, -4))
        rt.run_all()
        # Layer 0 divisions {1:3, 3:5}: widths 2+3=5 bits -> 1 byte.
        self.assertEqual(rt.cache_byte_report()[0]["a"], 1)
        # Layer 1 no divisions -> 0 bytes.
        self.assertEqual(rt.cache_byte_report()[1]["a"], 0)
        # Layer 2 uniform div 7 on indices (0,2): width 3*2=6 bits -> 1 byte.
        self.assertEqual(rt.cache_byte_report()[2]["a"], 1)

    def test_activation_report_contains_each_layer_input(self):
        rt, _, _ = build_interleaved_runtime()
        report = rt.activation_report()
        for sid, info in report.items():
            self.assertIn("original", info)
            self.assertEqual(set(info["layer_inputs"]), set(rt.samples[sid].records))
            for li, pair in info["layer_inputs"].items():
                self.assertEqual(pair, rt.samples[sid].records[li].input_pair)


class TestBatchCacheTruncationEndToEnd(unittest.TestCase):
    def test_bundle_records_rebuild_all_remainders(self):
        rt, _, _ = build_interleaved_runtime()
        bundle = rt.cache_bundle()
        for li, buf in bundle.items():
            decoded_all = buf.decode_all()
            layer = rt.layers[li]
            for entry in buf.entries:
                dec = decoded_all[entry.sample_id]
                self.assertTrue(dec.complete)
                cache = rt.samples[entry.sample_id].records[li]
                self.assertEqual(dec.digits, cache.remainders)
                # The packed cache alone is sufficient for full inversion.
                current = rt.samples[entry.sample_id]
                # Current state is at final depth; instead invert from the
                # layer's recorded output using decoded digits.
                restored = layer.inverse(cache.output_pair, dec)
                self.assertEqual(restored, cache.input_pair)

    def test_truncated_batch_buffer_all_cuts_oracle_prefix(self):
        rt, batch, _ = build_interleaved_runtime()
        bundle = rt.cache_bundle()
        for li, buf in bundle.items():
            truth = {
                e.sample_id: rt.samples[e.sample_id].records[li].remainders
                for e in buf.entries
            }
            for cut in range(0, len(buf.data) + 1):
                truncated = buf.data[:cut]
                for entry in buf.entries:
                    res = buf.decode(entry, data=truncated)
                    expected_digits = truth[entry.sample_id][: res.recovered]
                    self.assertEqual(res.digits, expected_digits,
                                     (li, cut, entry.sample_id, res))
                    # Strict mode must flag any incomplete cut.
                    if res.truncated:
                        with self.assertRaises(rl.TruncatedCacheError):
                            buf.decode(entry, data=truncated, strict=True)

    def test_truncated_first_record_cannot_pull_next_sample(self):
        # Minimal two-sample, one-layer case with distinctive digits and a
        # truncation inside the first record's bytes.
        identity4 = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))
        spec = rl.LayerSpec(
            name="t",
            weight=identity4,
            bias=(0, 0, 0, 0),
            divisions=rl.DivisionSpec.uniform((0, 1, 2, 3), 10),
        )
        rt = rl.BatchRuntime([spec])
        rt.add("A", (1000, 2000, 3000, 4000), (0, 0, 0, 0))
        rt.add("B", (9999, 9999, 9999, 9999), (0, 0, 0, 0))
        rt.run_all()
        buf = rt.layer_cache_buffer(0)
        # Each record: 4 digits * 4 bits = 16 bits = 2 bytes.
        self.assertEqual([e.length for e in buf.entries], [2, 2])
        # A remainders: 0,0,0,0 -> blob 00 00. B: 9,9,9,9 -> 0x99? bit pack
        # digits each 4 bits: nibbles 9 -> bytes 0x99, 0x99.
        self.assertEqual(buf.record_bytes("B"), b"\x99\x99")
        for cut in (0, 1, 2, 3):
            short = buf.data[:cut]
            da = buf.decode("A", data=short)
            db = buf.decode("B", data=short)
            self.assertEqual(da.digits, (0,) * da.recovered)
            # B must only recover digits from its own surviving region; with
            # cuts <= 2 there are no B bytes at all (B starts at offset 2).
            if cut <= 2:
                self.assertEqual(db.recovered, 0)
                self.assertEqual(db.digits, ())
            else:
                # cut == 3: one byte of B survives -> 2 complete digits.
                self.assertEqual(db.digits, (9, 9))

    def test_reorder_changes_buffer_concatenation_order(self):
        # Deterministic dim-2 identity layer: distinct packed records so the
        # concatenated bytes themselves reveal the batch order.
        spec = rl.LayerSpec(
            name="order-bytes",
            weight=((1, 0), (0, 1)),
            bias=(0, 0),
            divisions=rl.DivisionSpec.uniform((0, 1), 10),
        )
        rt = rl.BatchRuntime([spec])
        rt.add("a", (10, 20), (0, 0))   # remainders (0,0) -> 0x00
        rt.add("b", (11, 22), (0, 0))   # remainders (1,2) -> 0x21
        rt.run_all()
        buf_ab = rt.layer_cache_buffer(0)
        self.assertEqual([e.sample_id for e in buf_ab.entries], ["a", "b"])
        self.assertEqual(buf_ab.record_bytes("a"), b"\x00")
        self.assertEqual(buf_ab.record_bytes("b"), b"\x21")
        self.assertEqual(buf_ab.data, b"\x00\x21")

        rt.reorder(["b", "a"])
        buf_ba = rt.layer_cache_buffer(0)
        self.assertEqual([e.sample_id for e in buf_ba.entries], ["b", "a"])
        self.assertEqual(buf_ba.data, b"\x21\x00")
        self.assertEqual(buf_ba.record_bytes("b"), b"\x21")
        self.assertEqual(buf_ba.record_bytes("a"), b"\x00")
        # Decoding still correct after reorder.
        self.assertEqual(buf_ba.decode("a").digits, (0, 0))
        self.assertEqual(buf_ba.decode("b").digits, (1, 2))


class TestEmptyAndBoundaryRuntime(unittest.TestCase):
    def test_empty_runtime_reports(self):
        rt = rl.BatchRuntime(build_demo_layers(seed=1, dim=2))
        self.assertEqual(rt.current_order(), ())
        bundle = rt.cache_bundle()
        self.assertEqual(bundle.total_bytes(), 0)
        self.assertEqual(rt.layer_summary()[0]["samples"], [])
        self.assertEqual(rt.runtime_report().grand_cache_bytes, 0)

    def test_all_divisor_one_cache_zero_bytes_but_roundtrips(self):
        spec = rl.LayerSpec(
            name="div1", weight=((1, 0), (0, 1)), bias=(2, -3),
            divisions=rl.DivisionSpec.uniform((0, 1), 1),
        )
        rt = rl.BatchRuntime([spec])
        rt.add("x", (-5, 7), (3, -4))
        rt.run_all()
        self.assertEqual(rt.cache_byte_report()[0]["x"], 0)
        buf = rt.layer_cache_buffer(0)
        self.assertEqual(len(buf.data), 0)
        self.assertTrue(rt.verify_roundtrip("x"))

    def test_single_layer_pause_then_resume(self):
        spec = rl.LayerSpec(name="one", weight=((1,),), bias=(0,))
        rt = rl.BatchRuntime([spec])
        rt.add("x", (42,), (1,))
        rt.pause("x")
        self.assertEqual(rt.step(), [])
        self.assertEqual(rt.samples["x"].depth, 0)
        rt.resume("x")
        self.assertEqual(rt.step(), ["x"])
        self.assertEqual(rt.samples["x"].depth, 1)
        restored = rt.restore("x")
        self.assertEqual(restored, [((42,), (1,))])


if __name__ == "__main__":
    unittest.main(verbosity=2)
