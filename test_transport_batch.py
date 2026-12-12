"""Tests for the batched B17 transport scoring implementation.

Run with the mandated interpreter from the project root::

    /usr/local/bin/python3 -m unittest test_transport_batch -v

The contract under test is the published reference in ``B17.py``:
the same 28 masked Sinkhorn updates, float64, with zero marginal entries
carrying no mass.  The task tolerance is 1e-8 for both absolute and
relative per-score error.
"""

import sys
import unittest
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import B17  # noqa: E402  (importing B17 also pins torch to 1 thread)
from transport_batch import (  # noqa: E402
    batch_sinkhorn_states,
    batch_transport_scores,
    sequential_reference_scores,
)

torch.set_num_threads(1)

TOL = 1e-8


def max_errors(got: torch.Tensor, expected: torch.Tensor):
    """Return (max_abs, max_rel_on_nonzero_expected)."""
    diff = (got - expected).abs()
    max_abs = float(diff.max().item())
    nonzero = expected.abs() > 0
    if bool(nonzero.any()):
        rel = diff[nonzero] / expected[nonzero].abs()
        max_rel = float(rel.max().item())
    else:
        max_rel = 0.0
    # Scores whose reference value is exactly zero must themselves be ~0.
    zero_ref = ~nonzero
    max_abs_zero = float(diff[zero_ref].max().item()) if bool(zero_ref.any()) else 0.0
    return max_abs, max(max_rel, max_abs_zero)


def make_sparse_batch(seed, n=8, m=6, zero_threshold=0.35, scale=6.0, bump_col0=True):
    """Mirror B17.fixture's generator with controllable zero density."""
    g = torch.Generator().manual_seed(seed)
    C = torch.rand((n, m, m), generator=g, dtype=torch.float64) * scale
    A = torch.rand((n, m), generator=g, dtype=torch.float64)
    B = torch.rand((n, m), generator=g, dtype=torch.float64)
    if zero_threshold > 0:
        A[A < zero_threshold] = 0.0
        B[B < zero_threshold] = 0.0
    if bump_col0:
        A[:, 0] += 0.1
        B[:, 0] += 0.1
    A /= A.sum(1, keepdim=True)
    B /= B.sum(1, keepdim=True)
    return C, A, B


class TestAgainstPublishedFixture(unittest.TestCase):
    """Every canonical B17 fixture must match its own reference closure."""

    def _check(self, seed, tier):
        data, reference = B17.fixture(seed, tier)
        C, A, B = data["C"], data["A"], data["B"]
        expected = reference()
        got = batch_transport_scores(C, A, B)
        max_abs, max_rel = max_errors(got, expected)
        self.assertLessEqual(max_abs, TOL, f"seed={seed} tier={tier} abs={max_abs}")
        self.assertLessEqual(max_rel, TOL, f"seed={seed} tier={tier} rel={max_rel}")
        self.assertEqual(tuple(got.shape), tuple(expected.shape))
        self.assertEqual(got.dtype, torch.float64)
        self.assertTrue(bool(torch.isfinite(got).all()))
        # The independent per-matrix oracle must agree bitwise-ish too.
        seq = sequential_reference_scores(C, A, B)
        self.assertLessEqual(float((seq - expected).abs().max()), 0.0)
        return max_abs, max_rel

    def test_seed17_tier1_is_published_270x30(self):
        max_abs, max_rel = self._check(17, 1)
        self.assertLess(max_abs, 1e-12)
        self.assertLess(max_rel, 1e-12)

    def test_other_seeds_tier1(self):
        for seed in (1, 42, 12345, 99999):
            self._check(seed, 1)

    def test_tier0_small_7x7(self):
        for seed in (17, 7, 31337):
            self._check(seed, 0)

    def test_tier2_uses_same_270x30_shape(self):
        self._check(2026, 2)


class TestZeroMarginalEntries(unittest.TestCase):
    """Zero shares must select zero updates and carry no transport mass."""

    def test_sparse_random_matches_oracle_and_masks_states(self):
        C, A, B = make_sparse_batch(20240517, n=16, m=8, zero_threshold=0.45)
        expected = sequential_reference_scores(C, A, B)
        got = batch_transport_scores(C, A, B)
        max_abs, max_rel = max_errors(got, expected)
        self.assertLessEqual(max_abs, TOL)
        self.assertLessEqual(max_rel, TOL)

        a, u, v = batch_sinkhorn_states(C, A, B)
        self.assertTrue(bool((u[A == 0] == 0).all()))
        self.assertTrue(bool((v[B == 0] == 0).all()))
        # And every supported coordinate stayed finite and non-negative.
        self.assertTrue(bool(torch.isfinite(u).all() and torch.isfinite(v).all()))
        self.assertTrue(bool((u >= 0).all() and (v >= 0).all()))
        self.assertEqual(int((A == 0).sum()), int((u == 0).sum()))
        self.assertEqual(int((B == 0).sum()), int((v == 0).sum()))

    def test_disjoint_supports(self):
        # A mass lives on column 0 / 2, B mass on disjoint columns.
        C = torch.tensor(
            [
                [[0.0, 1.0, 2.0, 3.0],
                 [1.0, 0.0, 1.0, 2.0],
                 [2.0, 1.0, 0.0, 1.0],
                 [3.0, 2.0, 1.0, 0.0]],
                [[0.0, 5.0, 1.0, 2.0],
                 [5.0, 0.0, 2.0, 1.0],
                 [1.0, 2.0, 0.0, 5.0],
                 [2.0, 1.0, 5.0, 0.0]],
            ],
            dtype=torch.float64,
        )
        A = torch.tensor([[1.0, 0.0, 0.0, 0.0],
                         [0.0, 0.0, 1.0, 0.0]], dtype=torch.float64)
        B = torch.tensor([[0.0, 1.0, 0.0, 0.0],
                         [0.0, 0.0, 0.0, 1.0]], dtype=torch.float64)
        expected = sequential_reference_scores(C, A, B)
        got = batch_transport_scores(C, A, B)
        max_abs, max_rel = max_errors(got, expected)
        self.assertLessEqual(max_abs, TOL)
        self.assertLessEqual(max_rel, TOL)
        a, u, v = batch_sinkhorn_states(C, A, B)
        self.assertTrue(bool((u[:, [1, 3]] == 0).all()))  # A-zero rows
        self.assertTrue(bool((v[:, [0, 2]] == 0).all()))  # B-zero cols

    def test_many_zeros_extreme_sparsity(self):
        g = torch.Generator().manual_seed(555)
        n, m = 5, 10
        C = torch.rand((n, m, m), generator=g, dtype=torch.float64) * 12
        A = torch.zeros((n, m), dtype=torch.float64)
        B = torch.zeros((n, m), dtype=torch.float64)
        # Each row keeps exactly two positive shares.
        for i in range(n):
            cols = torch.randperm(m, generator=g)[:2]
            A[i, cols] = torch.tensor([0.3, 0.7], dtype=torch.float64)
            cols_b = torch.randperm(m, generator=g)[:2]
            B[i, cols_b] = torch.tensor([0.4, 0.6], dtype=torch.float64)
        expected = sequential_reference_scores(C, A, B)
        got = batch_transport_scores(C, A, B)
        max_abs, max_rel = max_errors(got, expected)
        self.assertLessEqual(max_abs, TOL)
        self.assertLessEqual(max_rel, TOL)


class TestShapesRoundsAndInputs(unittest.TestCase):
    def test_single_1x1_zero_cost_score_is_zero(self):
        C = torch.zeros((1, 1, 1), dtype=torch.float64)
        A = torch.ones((1, 1), dtype=torch.float64)
        B = torch.ones((1, 1), dtype=torch.float64)
        got = batch_transport_scores(C, A, B)
        self.assertEqual(got.shape, (1,))
        self.assertEqual(float(got[0].item()), 0.0)
        # Reference path agrees (and no relative error is claimed at zero).
        expected = sequential_reference_scores(C, A, B)
        self.assertEqual(float(expected[0].item()), 0.0)

    def test_rounds_parameter_matches_oracle(self):
        C, A, B = make_sparse_batch(77, n=4, m=5, zero_threshold=0.3)
        for rounds in (0, 1, 2, 28, 60):
            got = batch_transport_scores(C, A, B, rounds=rounds)
            expected = sequential_reference_scores(C, A, B, rounds=rounds)
            max_abs, max_rel = max_errors(got, expected)
            self.assertLessEqual(max_abs, TOL, f"rounds={rounds} abs={max_abs}")
            self.assertLessEqual(max_rel, TOL, f"rounds={rounds} rel={max_rel}")

    def test_numpy_and_float32_inputs(self):
        C, A, B = make_sparse_batch(88, n=3, m=4)
        got_np = batch_transport_scores(C.numpy(), A.numpy(), B.numpy())
        expected = sequential_reference_scores(C, A, B)
        self.assertEqual(got_np.dtype, torch.float64)
        self.assertLessEqual(float((got_np - expected).abs().max()), TOL)

        got_f32 = batch_transport_scores(C.float(), A.float(), B.float())
        self.assertEqual(got_f32.dtype, torch.float64)
        self.assertTrue(bool(torch.isfinite(got_f32).all()))

    def test_non_contiguous_input(self):
        C, A, B = make_sparse_batch(99, n=3, m=5)
        C_t = C.transpose(1, 2)  # non-contiguous batch of transposed matrices
        got = batch_transport_scores(C_t, A, B)
        expected = sequential_reference_scores(C_t, A, B)
        max_abs, max_rel = max_errors(got, expected)
        self.assertLessEqual(max_abs, TOL)
        self.assertLessEqual(max_rel, TOL)

    def test_bad_arguments(self):
        C = torch.rand((3, 4, 4), dtype=torch.float64)
        A = torch.rand((3, 4), dtype=torch.float64)
        B = torch.rand((3, 4), dtype=torch.float64)
        with self.assertRaises(ValueError):
            batch_transport_scores(C[:, 0, :], A, B)  # 2-D C
        with self.assertRaises(ValueError):
            batch_transport_scores(C, A[:, :3], B)
        with self.assertRaises(ValueError):
            batch_transport_scores(C, A, B, rounds=-1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
