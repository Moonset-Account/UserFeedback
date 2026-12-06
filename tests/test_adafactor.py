"""Tests for the sharded factorized second-order update."""

import json
import math
import unittest

import numpy as np

from factored_optim import (
    DEFAULT_EPS,
    Checkpoint,
    ShardingSpec,
    Shard,
    checkpoint_from_dict,
    checkpoint_to_dict,
    convert_checkpoint,
    init_checkpoint,
    make_shards,
    sharded_step,
    step_from_checkpoint,
    whole_matrix_step,
)


def _manual_expected(shards, row_state, col_state, decay):
    """Independent, straightforward reference implementation."""
    rows = max(s.row_start + s.grad.shape[0] for s in shards)
    cols = max(s.col_start + s.grad.shape[1] for s in shards)
    full_grad = np.zeros((rows, cols))
    full_mask = np.zeros((rows, cols), dtype=bool)
    for s in shards:
        r, c = s.row_start, s.col_start
        full_grad[r:r + s.grad.shape[0], c:c + s.grad.shape[1]] = np.where(
            s.mask, s.grad, 0.0
        )
        full_mask[r:r + s.grad.shape[0], c:c + s.grad.shape[1]] = s.mask

    new_row = row_state.copy()
    new_col = col_state.copy()
    for i in range(rows):
        vals = full_grad[i][full_mask[i]]
        if vals.size:
            new_row[i] = decay * row_state[i] + (1.0 - decay) * np.mean(vals ** 2)
    for j in range(cols):
        vals = full_grad[:, j][full_mask[:, j]]
        if vals.size:
            new_col[j] = decay * col_state[j] + (1.0 - decay) * np.mean(vals ** 2)

    valid_rows = full_mask.any(axis=1)
    mean_row = new_row[valid_rows].mean() if valid_rows.any() else 1.0
    approx = np.outer(new_row, new_col) / mean_row
    update = np.zeros((rows, cols))
    for i in range(rows):
        for j in range(cols):
            if full_mask[i, j]:
                update[i, j] = full_grad[i, j] / np.sqrt(approx[i, j] + DEFAULT_EPS)
    return new_row, new_col, update


class ShardedStepTest(unittest.TestCase):
    def test_single_shard_matches_whole_matrix(self):
        rng = np.random.default_rng(0)
        grad = rng.normal(size=(5, 7))
        row_state = rng.uniform(0.5, 2.0, size=5)
        col_state = rng.uniform(0.5, 2.0, size=7)
        spec = ShardingSpec.rowwise((5, 7), [5])
        shards = make_shards(grad, None, spec)

        sharded = sharded_step(shards, row_state, col_state, decay=0.6)
        whole = whole_matrix_step(grad, None, row_state, col_state, decay=0.6)

        np.testing.assert_allclose(sharded.row_state, whole.row_state)
        np.testing.assert_allclose(sharded.col_state, whole.col_state)
        np.testing.assert_allclose(sharded.update, whole.update)

    def test_unequal_shards_match_whole_matrix(self):
        rng = np.random.default_rng(1)
        grad = rng.normal(size=(7, 11))
        row_state = rng.uniform(0.5, 2.0, size=7)
        col_state = rng.uniform(0.5, 2.0, size=11)
        mask = rng.uniform(size=(7, 11)) > 0.35  # includes padding

        whole = whole_matrix_step(grad, mask, row_state, col_state, decay=0.8)

        for spec in (
            ShardingSpec.rowwise((7, 11), [2, 1, 4]),
            ShardingSpec.columnwise((7, 11), [3, 6, 2]),
        ):
            shards = make_shards(grad, mask, spec)
            sharded = sharded_step(shards, row_state, col_state, decay=0.8)
            np.testing.assert_allclose(sharded.row_state, whole.row_state)
            np.testing.assert_allclose(sharded.col_state, whole.col_state)
            np.testing.assert_allclose(sharded.update, whole.update)
            np.testing.assert_allclose(sharded.approx, whole.approx)
            np.testing.assert_array_equal(sharded.row_counts, whole.row_counts)
            np.testing.assert_array_equal(sharded.col_counts, whole.col_counts)

    def test_manual_reference_agrees(self):
        rng = np.random.default_rng(2)
        grad = rng.normal(size=(6, 9))
        mask = rng.uniform(size=(6, 9)) > 0.3
        row_state = rng.uniform(0.5, 2.0, size=6)
        col_state = rng.uniform(0.5, 2.0, size=9)
        spec = ShardingSpec.columnwise((6, 9), [4, 2, 3])
        shards = make_shards(grad, mask, spec)

        result = sharded_step(shards, row_state, col_state, decay=0.7)
        exp_row, exp_col, exp_update = _manual_expected(
            shards, row_state, col_state, 0.7
        )
        np.testing.assert_allclose(result.row_state, exp_row, atol=1e-12)
        np.testing.assert_allclose(result.col_state, exp_col, atol=1e-12)
        np.testing.assert_allclose(result.update, exp_update, atol=1e-12)

    def test_equal_shard_shape_and_unequal_shard_shape_agree(self):
        rng = np.random.default_rng(3)
        grad = rng.normal(size=(8, 6))
        mask = rng.uniform(size=(8, 6)) > 0.4
        row_state = np.ones(8)
        col_state = np.ones(6)

        equal = sharded_step(
            make_shards(grad, mask, ShardingSpec.rowwise((8, 6), [2, 2, 2, 2])),
            row_state, col_state, decay=0.5,
        )
        unequal = sharded_step(
            make_shards(grad, mask, ShardingSpec.rowwise((8, 6), [1, 3, 2, 2])),
            row_state, col_state, decay=0.5,
        )
        np.testing.assert_allclose(equal.row_state, unequal.row_state)
        np.testing.assert_allclose(equal.col_state, unequal.col_state)
        np.testing.assert_allclose(equal.update, unequal.update)

    def test_split_axis_differs_from_matrix_axis(self):
        # Column-only shards must still recompute row statistics correctly.
        rng = np.random.default_rng(4)
        grad = rng.normal(size=(4, 12))
        mask = rng.uniform(size=(4, 12)) > 0.25
        row_state = rng.uniform(0.5, 2.0, size=4)
        col_state = rng.uniform(0.5, 2.0, size=12)

        whole = whole_matrix_step(grad, mask, row_state, col_state, decay=0.9)
        sharded = sharded_step(
            make_shards(grad, mask, ShardingSpec.columnwise((4, 12), [1, 5, 6])),
            row_state, col_state, decay=0.9,
        )
        np.testing.assert_allclose(sharded.row_state, whole.row_state)
        np.testing.assert_allclose(sharded.col_state, whole.col_state)
        np.testing.assert_allclose(sharded.update, whole.update)


class PaddingTest(unittest.TestCase):
    def test_padding_never_affects_statistics(self):
        grad = np.array([[1.0, 2.0], [3.0, 4.0]])
        # Column 1 row 1 is padding; a huge sentinel gradient sits there.
        sentinel_grad = grad.copy()
        sentinel_grad[1, 1] = 1e6
        mask = np.array([[True, True], [True, False]])
        row_state = np.array([0.5, 0.5])
        col_state = np.array([0.5, 0.5])

        base = whole_matrix_step(grad, mask, row_state, col_state, decay=0.0)
        poisoned = whole_matrix_step(
            sentinel_grad, mask, row_state, col_state, decay=0.0
        )
        np.testing.assert_allclose(base.row_state, poisoned.row_state)
        np.testing.assert_allclose(base.col_state, poisoned.col_state)
        np.testing.assert_allclose(base.update, poisoned.update)
        self.assertEqual(base.update[1, 1], 0.0)

    def test_fully_masked_row_and_column_keep_old_state(self):
        rng = np.random.default_rng(5)
        grad = rng.normal(size=(5, 5))
        mask = np.ones((5, 5), dtype=bool)
        mask[2, :] = False   # row 2 has no valid entries
        mask[:, 3] = False   # column 3 has no valid entries
        row_state = rng.uniform(0.5, 2.0, size=5)
        col_state = rng.uniform(0.5, 2.0, size=5)

        result = sharded_step(
            make_shards(grad, mask, ShardingSpec.rowwise((5, 5), [2, 3])),
            row_state, col_state, decay=0.0,
        )
        np.testing.assert_allclose(result.row_state[2], row_state[2])
        np.testing.assert_allclose(result.col_state[3], col_state[3])
        # The stale row and column must not enter the normalizer.
        expected_mean = np.mean(result.row_state[[True, True, False, True, True]])
        self.assertAlmostEqual(result.mean_valid_row_state, expected_mean)
        self.assertFalse(result.valid_rows[2])
        self.assertFalse(result.valid_cols[3])
        np.testing.assert_allclose(result.update[2, :], 0.0)
        np.testing.assert_allclose(result.update[:, 3], 0.0)

    def test_all_padding_is_handled_without_nan(self):
        grad = np.zeros((3, 3))
        mask = np.zeros((3, 3), dtype=bool)
        result = sharded_step(
            make_shards(grad, mask, ShardingSpec.rowwise((3, 3), [1, 2])),
            np.array([1.0, 2.0, 3.0]), np.array([1.0, 1.0, 1.0]), decay=0.0,
        )
        np.testing.assert_array_equal(result.row_state, np.array([1.0, 2.0, 3.0]))
        np.testing.assert_array_equal(result.col_state, np.array([1.0, 1.0, 1.0]))
        self.assertTrue(np.all(result.update == 0.0))
        self.assertFalse(np.any(np.isnan(result.update)))
        self.assertEqual(result.mean_valid_row_state, 0.0)


class CheckpointTest(unittest.TestCase):
    def test_step_from_checkpoint_advances_counter(self):
        rng = np.random.default_rng(6)
        grad = rng.normal(size=(3, 5))
        ckpt = init_checkpoint((3, 5), decay=0.9, fill=1.0)
        spec = ShardingSpec.rowwise((3, 5), [1, 2])
        updated, result = step_from_checkpoint(ckpt, make_shards(grad, None, spec))
        self.assertEqual(updated.step, 1)
        self.assertEqual(updated.decay, 0.9)
        np.testing.assert_allclose(updated.row_state, result.row_state)
        np.testing.assert_allclose(updated.col_state, result.col_state)

    def test_decay_one_freezes_state(self):
        grad = np.array([[1.0, 2.0], [3.0, 4.0]])
        row_state = np.array([0.5, 0.5])
        col_state = np.array([0.5, 0.5])
        result = whole_matrix_step(grad, None, row_state, col_state, decay=1.0)
        np.testing.assert_allclose(result.row_state, row_state)
        np.testing.assert_allclose(result.col_state, col_state)

    def test_decay_zero_uses_current_shard_mean(self):
        grad = np.array([[1.0, 2.0], [3.0, 4.0]])
        row_state = np.array([100.0, 100.0])
        col_state = np.array([100.0, 100.0])
        result = whole_matrix_step(grad, None, row_state, col_state, decay=0.0)
        # Mean of squared gradients along each axis.
        np.testing.assert_allclose(result.row_state, [2.5, 12.5])
        np.testing.assert_allclose(result.col_state, [5.0, 10.0])

    def test_convert_checkpoint_to_other_axis_and_widths(self):
        rng = np.random.default_rng(7)
        ckpt = Checkpoint(
            row_state=rng.uniform(0.5, 2.0, size=6),
            col_state=rng.uniform(0.5, 2.0, size=10),
            decay=0.85,
            step=4,
            sharding=ShardingSpec.rowwise((6, 10), [2, 1, 3]),
        )
        target = ShardingSpec.columnwise((6, 10), [4, 6])
        converted = convert_checkpoint(ckpt, target)
        np.testing.assert_array_equal(converted.row_state, ckpt.row_state)
        np.testing.assert_array_equal(converted.col_state, ckpt.col_state)
        self.assertEqual(converted.step, ckpt.step)
        self.assertEqual(converted.decay, ckpt.decay)
        self.assertEqual(converted.sharding, target)

        # The converted checkpoint must reproduce the same next step.
        grad = rng.normal(size=(6, 10))
        mask = rng.uniform(size=(6, 10)) > 0.3
        a, ra = step_from_checkpoint(ckpt, make_shards(grad, mask, ckpt.sharding))
        b, rb = step_from_checkpoint(converted, make_shards(grad, mask, target))
        np.testing.assert_allclose(a.row_state, b.row_state)
        np.testing.assert_allclose(a.col_state, b.col_state)
        np.testing.assert_allclose(ra.update, rb.update)

    def test_convert_checkpoint_rejects_shape_mismatch(self):
        ckpt = init_checkpoint((4, 5), decay=0.9)
        with self.assertRaises(ValueError):
            convert_checkpoint(ckpt, ShardingSpec.rowwise((5, 4), [5]))

    def test_checkpoint_serialization_round_trip(self):
        ckpt = Checkpoint(
            row_state=np.array([1.0, 2.0, 3.0]),
            col_state=np.array([4.0, 5.0]),
            decay=0.75,
            step=2,
            sharding=ShardingSpec.columnwise((3, 2), [1, 1]),
        )
        payload = checkpoint_to_dict(ckpt)
        text = json.dumps(payload)
        restored = checkpoint_from_dict(json.loads(text))
        np.testing.assert_allclose(restored.row_state, ckpt.row_state)
        np.testing.assert_allclose(restored.col_state, ckpt.col_state)
        self.assertEqual(restored.decay, ckpt.decay)
        self.assertEqual(restored.step, ckpt.step)
        self.assertEqual(restored.sharding, ckpt.sharding)


class InterleavingTest(unittest.TestCase):
    def test_column_then_row_shard_sequence_equals_whole(self):
        rng = np.random.default_rng(8)
        grad = rng.normal(size=(5, 8))
        mask = rng.uniform(size=(5, 8)) > 0.3
        row_state = rng.uniform(0.5, 2.0, size=5)
        col_state = rng.uniform(0.5, 2.0, size=8)

        whole = whole_matrix_step(grad, mask, row_state, col_state, decay=0.6)

        # Two deliberately interleaved, non-uniform tilings.
        row_shards = make_shards(grad, mask, ShardingSpec.rowwise((5, 8), [2, 3]))
        col_shards = make_shards(grad, mask, ShardingSpec.columnwise((5, 8), [3, 5]))
        r1 = sharded_step(row_shards, row_state, col_state, decay=0.6)
        r2 = sharded_step(col_shards, row_state, col_state, decay=0.6)
        np.testing.assert_allclose(r1.row_state, whole.row_state)
        np.testing.assert_allclose(r1.col_state, whole.col_state)
        np.testing.assert_allclose(r2.row_state, whole.row_state)
        np.testing.assert_allclose(r2.col_state, whole.col_state)


class OddTilingTest(unittest.TestCase):
    def test_single_row_and_single_col_shards(self):
        rng = np.random.default_rng(9)
        grad = rng.normal(size=(3, 4))
        row_state = np.array([1.0, 2.0, 3.0])
        col_state = np.array([1.0, 2.0, 3.0, 4.0])
        whole = whole_matrix_step(grad, None, row_state, col_state, decay=0.5)

        by_rows = sharded_step(
            make_shards(grad, None, ShardingSpec.rowwise((3, 4), [1, 1, 1])),
            row_state, col_state, decay=0.5,
        )
        by_cols = sharded_step(
            make_shards(grad, None, ShardingSpec.columnwise((3, 4), [1, 1, 1, 1])),
            row_state, col_state, decay=0.5,
        )
        for got in (by_rows, by_cols):
            np.testing.assert_allclose(got.row_state, whole.row_state)
            np.testing.assert_allclose(got.col_state, whole.col_state)
            np.testing.assert_allclose(got.update, whole.update)


class ValidationTest(unittest.TestCase):
    def test_overlapping_shards_rejected(self):
        g = np.zeros((2, 2))
        m = np.ones((2, 2), dtype=bool)
        shards = [Shard(0, 0, g, m), Shard(0, 0, g, m)]
        with self.assertRaises(ValueError):
            sharded_step(shards, np.ones(2), np.ones(2), decay=0.9)

    def test_incomplete_tiling_rejected(self):
        g = np.zeros((2, 2))
        m = np.ones((2, 2), dtype=bool)
        # Missing row 1.
        with self.assertRaises(ValueError):
            sharded_step([Shard(0, 0, g[:1], m[:1])], np.ones(2), np.ones(2), decay=0.9)

    def test_mask_shape_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            sharded_step(
                [Shard(0, 0, np.zeros((2, 2)), np.ones((2, 3), dtype=bool))],
                np.ones(2), np.ones(2), decay=0.9,
            )

    def test_non_boolean_mask_rejected(self):
        with self.assertRaises(TypeError):
            sharded_step(
                [Shard(0, 0, np.zeros((2, 2)), np.ones((2, 2), dtype=np.int8))],
                np.ones(2), np.ones(2), decay=0.9,
            )

    def test_bad_decay_rejected(self):
        g = np.zeros((2, 2))
        m = np.ones((2, 2), dtype=bool)
        for decay in (-0.1, 1.5, float("nan")):
            with self.assertRaises(ValueError):
                sharded_step([Shard(0, 0, g, m)], np.ones(2), np.ones(2), decay=decay)

    def test_negative_state_rejected(self):
        with self.assertRaises(ValueError):
            sharded_step(
                [Shard(0, 0, np.zeros((2, 2)), np.ones((2, 2), dtype=bool))],
                np.array([1.0, -1.0]), np.ones(2), decay=0.9,
            )

    def test_state_length_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            sharded_step(
                [Shard(0, 0, np.zeros((2, 3)), np.ones((2, 3), dtype=bool))],
                np.ones(2), np.ones(2), decay=0.9,
            )

    def test_spec_widths_must_sum(self):
        with self.assertRaises(ValueError):
            ShardingSpec.rowwise((4, 3), [2, 1])
        with self.assertRaises(ValueError):
            ShardingSpec.rowwise((4, 3), [2, 0, 2])

    def test_eps_must_be_non_negative(self):
        g = np.zeros((2, 2))
        m = np.ones((2, 2), dtype=bool)
        with self.assertRaises(ValueError):
            sharded_step([Shard(0, 0, g, m)], np.ones(2), np.ones(2), decay=0.9, eps=-1.0)


if __name__ == "__main__":
    unittest.main()
