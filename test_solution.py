"""Differential and edge-case tests for solution.histograms against S23.reference."""

import numpy as np
import pytest

import S23
import solution


def recompute(a, b, edges, edits):
    """The published reference algorithm, applied to explicit inputs."""
    out = [S23.snapshot(a, b, edges)]
    for which, i, v in edits:
        (b if which else a)[i] = v
        out.append(S23.snapshot(a, b, edges))
    return np.array(out)


@pytest.mark.parametrize("seed", list(range(30)))
def test_matches_reference_over_seeds(seed):
    a, b, edges, edits = S23.fixture(seed)
    got = solution.histograms(a, b, edges, edits)

    a0, b0, e0, ed0 = S23.fixture(seed)
    want = recompute(a0, b0, e0, ed0)
    assert got.shape == want.shape
    assert got.dtype == np.int64
    assert np.array_equal(got, want)


def test_all_97_snapshots_present():
    a, b, edges, edits = S23.fixture(17)
    got = solution.histograms(a, b, edges, edits)
    assert got.shape == (96 + 1, edges.size - 1) == (97, 8)


def test_repeated_corrections_of_same_id_compose():
    """Correct the same ID twice; the zero-lag bin and neighbours must not double-count."""
    a = np.array([900, 899, 901, 5, 7, 900], dtype=np.int64)
    b = np.array([900, 900, 901, 5, 8, 900], dtype=np.int64)
    edges = np.array([-1, 0, 1], dtype=np.int64)
    edits = [
        (0, 0, 901),   # a[0]: 900 -> 901
        (0, 0, 900),   # a[0]: 901 -> 900  (returns to the original value)
        (1, 1, 899),   # b[1]: 900 -> 899
        (1, 1, 900),   # b[1]: 899 -> 900
        (0, 0, 1500),  # same ID again, far away
        (1, 1, 901),
    ]
    a0, b0 = a.copy(), b.copy()
    got = solution.histograms(a, b, edges, edits)
    want = recompute(a0, b0, edges, edits)
    assert np.array_equal(got, want)


def test_zero_lag_and_neighbours_with_heavy_ties():
    """Every observation at the same timestamp: all pairs land in the zero-lag bin."""
    n = 200
    a = np.full(n, 900, dtype=np.int64)
    b = np.full(n, 900, dtype=np.int64)
    edges = np.array([-1, 0, 1], dtype=np.int64)
    edits = [(j % 2, j % n, 901 if j % 3 == 0 else 900) for j in range(20)]
    a0, b0 = a.copy(), b.copy()
    got = solution.histograms(a, b, edges, edits)
    want = recompute(a0, b0, edges, edits)
    assert np.array_equal(got, want)


def test_correction_to_same_value_is_noop():
    a = np.array([3, 10, 10, 40], dtype=np.int64)
    b = np.array([2, 10, 11, 39], dtype=np.int64)
    edges = np.array([-1, 0, 1, 2], dtype=np.int64)
    edits = [(0, 1, 10), (1, 1, 10), (0, 0, 3)]
    a0, b0 = a.copy(), b.copy()
    got = solution.histograms(a, b, edges, edits)
    want = recompute(a0, b0, edges, edits)
    assert np.array_equal(got, want)


def test_inputs_updated_in_place_like_reference():
    a, b, edges, edits = S23.fixture(5)
    a_ref, b_ref, _, _ = S23.fixture(5)
    solution.histograms(a, b, edges, edits)

    a2, b2, _, _ = S23.fixture(5)
    for which, i, v in edits:
        (b2 if which else a2)[i] = v

    assert np.array_equal(a, a2)
    assert np.array_equal(b, b2)


def test_no_edits_returns_only_initial_row():
    a = np.array([1, 2, 3], dtype=np.int64)
    b = np.array([2, 3, 4], dtype=np.int64)
    edges = np.array([-2, -1, 0, 1, 2], dtype=np.int64)
    got = solution.histograms(a, b, edges, [])
    assert got.shape == (1, 4)
    assert np.array_equal(got[0], S23.snapshot(a, b, edges))


@pytest.mark.parametrize("na,nb", [(1, 1), (1, 5), (5, 1), (0, 4), (4, 0)])
def test_degenerate_sizes(na, nb):
    a = np.arange(na, dtype=np.int64) + 10
    b = np.arange(nb, dtype=np.int64) + 10
    edges = np.array([-3, -1, 0, 1, 3], dtype=np.int64)
    edits = []
    if na:
        edits.append((0, 0, 12))
    if nb:
        edits.append((1, 0, 12))
    a0, b0 = a.copy(), b.copy()
    got = solution.histograms(a, b, edges, edits)
    want = recompute(a0, b0, edges, edits)
    assert got.shape == want.shape
    assert np.array_equal(got, want)


def test_duplicate_edges():
    a = np.array([5, 6, 7, 8], dtype=np.int64)
    b = np.array([5, 7, 7, 9], dtype=np.int64)
    edges = np.array([-1, 0, 0, 1], dtype=np.int64)
    edits = [(1, 0, 7)]
    a0, b0 = a.copy(), b.copy()
    got = solution.histograms(a, b, edges, edits)
    want = recompute(a0, b0, edges, edits)
    assert np.array_equal(got, want)


def test_extreme_values_do_not_overflow_int64_arithmetic():
    big = 2**31
    a = np.array([-big, 0, big], dtype=np.int64)
    b = np.array([-big, 0, big], dtype=np.int64)
    edges = np.array([-big, -1, 0, 1, big], dtype=np.int64)
    edits = [(0, 0, big), (1, 2, -big)]
    a0, b0 = a.copy(), b.copy()
    got = solution.histograms(a, b, edges, edits)
    want = recompute(a0, b0, edges, edits)
    assert np.array_equal(got, want)


def test_random_duplicate_heavy_fixtures():
    rng = np.random.default_rng(1234)
    for trial in range(20):
        n = int(rng.integers(3, 60))
        m = int(rng.integers(3, 60))
        a = rng.integers(0, 6, n).astype(np.int64)
        b = rng.integers(0, 6, m).astype(np.int64)
        edges = np.array(sorted(set(int(x) for x in rng.integers(-4, 6, 5))), dtype=np.int64)
        ne = int(rng.integers(0, 25))
        edits = []
        for _ in range(ne):
            which = int(rng.integers(0, 2))
            limit = m if which else n
            edits.append((which, int(rng.integers(0, limit)), int(rng.integers(0, 6))))
        a0, b0 = a.copy(), b.copy()
        got = solution.histograms(a, b, edges, edits)
        want = recompute(a0, b0, edges, edits)
        assert np.array_equal(got, want), f"trial {trial}"


def test_reference_wrapper_matches_published_reference():
    for seed in (0, 1, 17, 99):
        assert np.array_equal(solution.reference(seed), S23.reference(seed))
