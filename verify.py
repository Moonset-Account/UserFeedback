#!/usr/bin/env python3
"""Local verification entry point for the rotated-selection task.

Run with::

    /usr/local/bin/python3 verify.py

Every check prints one JSON observation line and the script exits non-zero if
any check fails.  The public reference ``B11.py`` is imported unchanged and is
used as the ground truth; nothing here modifies it.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import B11  # noqa: E402  (public reference material, kept as published)
import selection  # noqa: E402

torch.set_num_threads(1)

ALLOC_LIMIT = 320 * 1024
SPEED_DIVISOR = 10.0

OBSERVATIONS = []
FAILURES = []


def observe(check: str, ok: bool, **fields) -> bool:
    record = {"check": check, "ok": bool(ok)}
    record.update(fields)
    OBSERVATIONS.append(record)
    print(json.dumps(record, ensure_ascii=False, allow_nan=False))
    if not ok:
        FAILURES.append(check)
    return ok


# --------------------------------------------------------------------------
# Independent per-point reference, transcribed from B11.fixture's ``ref``.
# --------------------------------------------------------------------------
def reference_mask(x, y, polygon):
    x = torch.as_tensor(x)
    y = torch.as_tensor(y)
    polygon = torch.as_tensor(polygon)
    single = x.dim() == 1
    if single:
        x = x.reshape(1, -1)
        y = y.reshape(1, -1)
    if polygon.dim() == 2:
        polys = [polygon.tolist()] * x.shape[0]
    else:
        polys = polygon.tolist()
    out = []
    for a, b, P in zip(x.tolist(), y.tolist(), polys):
        result = []
        for X, Y in zip(a, b):
            signs = [
                (w - u) * (Y - v) - (z - v) * (X - u)
                for (u, v), (w, z) in zip(P, P[1:] + P[:1])
            ]
            result.append(min(signs) >= 0 or max(signs) <= 0)
        out.append(result)
    tensor = torch.tensor(out, dtype=torch.bool)
    return tensor.reshape(-1) if single else tensor


def naive_sign_mask(x, y, polygon):
    """The tempting batch shortcut: accept only a single consistent orientation.

    It drops on-edge points of reversed polygons, which is exactly the batch vs
    per-image disagreement this task is about.
    """
    x = torch.as_tensor(x, dtype=torch.int64)
    y = torch.as_tensor(y, dtype=torch.int64)
    polygon = torch.as_tensor(polygon, dtype=torch.int64)
    single = polygon.dim() == 2
    if single:
        polygon = polygon.unsqueeze(0)
    nxt = torch.roll(polygon, -1, dims=1)
    dx = (nxt[..., 0] - polygon[..., 0]).unsqueeze(1)   # (b, 1, edges)
    dy = (nxt[..., 1] - polygon[..., 1]).unsqueeze(1)
    u = polygon[..., 0].unsqueeze(1)
    v = polygon[..., 1].unsqueeze(1)
    X = x.unsqueeze(-1)                                  # (b, q, 1)
    Y = y.unsqueeze(-1)
    cross = dx * (Y - v) - dy * (X - u)
    inside = (cross >= 0).all(-1)
    return inside[0] if single else inside


def exact(a: torch.Tensor, b: torch.Tensor) -> bool:
    return a.shape == b.shape and torch.equal(a.to(torch.bool), b.to(torch.bool))


# --------------------------------------------------------------------------
# 1. Parity with the published reference on both published tiers.
# --------------------------------------------------------------------------
def check_reference_parity(seeds=(17, 3, 101, 5, 2026)):
    for seed in seeds:
        for tier in (0, 1):
            data, ref = B11.fixture(seed, tier)
            expected = ref()
            got = selection.inside_mask(data["x"], data["y"], data["polygon"])
            mismatch = int((got != expected).sum())
            observe(
                f"parity/seed={seed}/tier={tier}",
                mismatch == 0 and got.shape == expected.shape,
                shape=list(got.shape),
                mismatches=mismatch,
                selected=int(got.sum()),
            )


# --------------------------------------------------------------------------
# 2. The reported symptom: batch output must equal per-image output, including
#    for reversed vertex order and points sitting exactly on an edge.
# --------------------------------------------------------------------------
def check_batch_equals_per_image():
    data, _ = B11.fixture(17, 1)
    x, y, polygon = data["x"], data["y"], data["polygon"]

    batch = selection.inside_mask(x, y, polygon)
    per_image = torch.stack(
        [selection.inside_mask(x[i], y[i], polygon[i]) for i in range(x.shape[0])]
    )
    observe(
        "consistency/batch-vs-per-image",
        exact(batch, per_image),
        mismatches=int((batch != per_image).sum()),
    )

    # The fixture reverses the vertex order of every third image; make sure that
    # alone does not change any verdict.
    reversed_poly = polygon.flip(1)
    batch_rev = selection.inside_mask(x, y, reversed_poly)
    observe(
        "consistency/vertex-order-invariance",
        exact(batch_rev, batch),
        mismatches=int((batch_rev != batch).sum()),
        reversed_images=int(polygon.shape[0] // 3 + 1),
    )

    # Points with a zero sign (on an edge line) must get the same verdict with
    # either vertex order.  Note this set includes points on an edge's
    # extension, which the reference correctly rejects.
    zero_sign = []
    for i, P in enumerate(polygon.tolist()):
        for j, (X, Y) in enumerate(zip(x[i].tolist(), y[i].tolist())):
            signs = [
                (w - u) * (Y - v) - (z - v) * (X - u)
                for (u, v), (w, z) in zip(P, P[1:] + P[:1])
            ]
            if 0 in signs:
                zero_sign.append((i, j))
    rows = torch.tensor([i for i, _ in zero_sign])
    cols = torch.tensor([j for _, j in zero_sign])
    observe(
        "consistency/zero-sign-points-survive-reversal",
        exact(batch[rows, cols], batch_rev[rows, cols]),
        zero_sign_points=len(zero_sign),
        selected=int(batch[rows, cols].sum()),
    )

    # The subset that really lies on a *segment* must all be selected.
    from_segment = []
    for i, P in enumerate(polygon.tolist()):
        for j, (X, Y) in enumerate(zip(x[i].tolist(), y[i].tolist())):
            for (u, v), (w, z) in zip(P, P[1:] + P[:1]):
                if (w - u) * (Y - v) - (z - v) * (X - u) == 0 and (
                    min(u, w) <= X <= max(u, w) and min(v, z) <= Y <= max(v, z)
                ):
                    from_segment.append((i, j))
                    break
    sr = torch.tensor([i for i, _ in from_segment])
    sc = torch.tensor([j for _, j in from_segment])
    ref_vals = reference_mask(x, y, polygon)[sr, sc]
    observe(
        "consistency/on-segment-points-selected",
        bool(ref_vals.all()) and exact(batch[sr, sc], ref_vals) and exact(batch_rev[sr, sc], ref_vals),
        on_segment_points=len(from_segment),
        selected_reference=int(ref_vals.sum()),
    )


# --------------------------------------------------------------------------
# 3. Boundary structure: vertices, on-edge points, bounding-box-only points.
# --------------------------------------------------------------------------
def check_boundary_structure():
    # Diamond with integer vertices; (1,1) lies exactly on the edge from (2,0)
    # to (0,2), (2,2) is only inside the bounding box, (0,0) is strictly
    # inside, (2,0) is a vertex, (3,0) is outside the bounding box.
    diamond = torch.tensor([[2, 0], [0, 2], [-2, 0], [0, -2]])
    pts = torch.tensor([[0, 0], [1, 1], [2, 2], [2, 0], [3, 0], [1, 0], [-1, -1], [-2, 2]])
    x = pts[:, 0].reshape(1, -1)
    y = pts[:, 1].reshape(1, -1)
    expected = reference_mask(x, y, diamond)
    expected_row = [True, True, False, True, False, True, True, False]

    for label, poly in (
        ("counter-clockwise", diamond),
        ("clockwise", diamond.flip(0)),
        ("inverted-order", diamond[[1, 0, 3, 2]]),
    ):
        got = selection.inside_mask(x, y, poly)
        observe(
            f"boundary/{label}",
            got.tolist() == [expected_row] and exact(got, reference_mask(x, y, poly)),
            values=got.tolist()[0],
        )

    # The naive orientation-only shortcut must disagree here, otherwise the
    # boundary coverage above is vacuous.
    naive = naive_sign_mask(x, y, diamond.flip(0)).tolist()[0]
    observe(
        "boundary/discriminates-orientation-bug",
        naive != expected_row,
        naive_values=naive,
        reference_values=expected_row,
    )

    # Vertices are always selected, for both orientations.
    vertex_only = torch.tensor([[2, 0], [0, 2], [-2, 0], [0, -2]])
    vx = vertex_only[:, 0].reshape(1, -1)
    vy = vertex_only[:, 1].reshape(1, -1)
    for label, poly in (("ccw", diamond), ("cw", diamond.flip(0))):
        got = selection.inside_mask(vx, vy, poly)
        observe(f"boundary/vertices/{label}", bool(got.all()), values=got.tolist()[0])

    # A shared polygon (2-D) must broadcast across several images.
    bx = torch.stack([pts[:, 0], pts[:, 0], pts[:, 0]])
    by = torch.stack([pts[:, 1], pts[:, 1], pts[:, 1]])
    shared = selection.inside_mask(bx, by, diamond)
    observe(
        "boundary/shared-polygon-broadcast",
        shared.shape == (3, pts.shape[0]) and bool((shared == shared[0]).all()),
        shape=list(shared.shape),
    )


# --------------------------------------------------------------------------
# 3. Randomized property test against the per-point reference.
# --------------------------------------------------------------------------
def _random_convex_polygon(edges: int, gen: torch.Generator) -> torch.Tensor:
    import math

    centre_x = int(torch.randint(-3, 4, (1,), generator=gen))
    centre_y = int(torch.randint(-3, 4, (1,), generator=gen))
    radius = int(torch.randint(3, 7, (1,), generator=gen))
    angles = sorted(
        float(torch.rand(1, generator=gen)) * 2.0 * math.pi for _ in range(edges)
    )
    pts = []
    for a in angles:
        px = centre_x + int(round(radius * math.cos(a)))
        py = centre_y + int(round(radius * math.sin(a)))
        if pts and (px, py) == pts[-1]:
            continue
        pts.append((px, py))
    if len(pts) < 3:
        pts = [(-2, -2), (3, -1), (0, 3)]
    poly = torch.tensor(pts)
    # Verify convexity in the order produced; a non-convex polygon would make
    # the reference formula itself non-authoritative.
    nxt = torch.roll(poly, -1, 0)
    prev = torch.roll(poly, 1, 0)
    cr = (poly[:, 0] - prev[:, 0]) * (nxt[:, 1] - poly[:, 1]) - (
        poly[:, 1] - prev[:, 1]
    ) * (nxt[:, 0] - poly[:, 0])
    if not (bool((cr > 0).all()) or bool((cr < 0).all())):
        raise ValueError("generated polygon is not convex")
    return poly


def check_randomized_property(rounds=150):
    gen = torch.Generator().manual_seed(9001)
    mismatches = 0
    cases = 0
    on_edge_probes = 0
    for _ in range(rounds):
        edges = int(torch.randint(3, 7, (1,), generator=gen))
        try:
            poly = _random_convex_polygon(edges, gen)
        except ValueError:
            continue
        poly = poly * 2  # even lattice, so edge midpoints stay integral
        if bool(torch.rand(1, generator=gen) < 0.5):
            poly = poly.flip(0)
        q = int(torch.randint(1, 40, (1,), generator=gen))
        x = torch.randint(-8, 9, (1, q), generator=gen)
        y = torch.randint(-8, 9, (1, q), generator=gen)

        verts = poly.t().reshape(2, -1)                     # (2, edges)
        mids = ((poly + torch.roll(poly, -1, 0)) // 2).t()  # (2, edges) on-edge
        probe_x = torch.cat([x, verts[:1], mids[:1]], 1)
        probe_y = torch.cat([y, verts[1:], mids[1:]], 1)

        got = selection.inside_mask(probe_x, probe_y, poly)
        expected = reference_mask(probe_x, probe_y, poly)
        cases += 1
        on_edge_probes += int(verts.shape[1] + mids.shape[1])
        if not exact(got, expected):
            mismatches += 1
        # Reference must accept every vertex and every on-edge point here.
        if not bool(expected[0, q:].all()):
            mismatches += 1
    observe(
        "property/randomized",
        mismatches == 0,
        cases=cases,
        on_edge_probes=on_edge_probes,
        mismatches=mismatches,
    )


# --------------------------------------------------------------------------
# 4. Float inputs must keep the reference's exact arithmetic.
# --------------------------------------------------------------------------
def check_float_parity():
    gen = torch.Generator().manual_seed(4242)
    poly = torch.tensor([[0.5, 0.0], [0.0, 1.5], [-1.25, 0.0], [0.0, -1.75]])
    x = (torch.randint(-300, 301, (3, 40), generator=gen).double() / 4.0).float()
    y = (torch.randint(-300, 301, (3, 40), generator=gen).double() / 4.0).float()
    got = selection.inside_mask(x, y, poly)
    expected = reference_mask(x, y, poly)
    observe(
        "float/float32-query",
        exact(got, expected),
        mismatches=int((got != expected).sum()),
    )

    xd = x.double()
    yd = y.double()
    observe(
        "float/float64-query",
        exact(selection.inside_mask(xd, yd, poly), reference_mask(xd, yd, poly)),
    )


# --------------------------------------------------------------------------
# 5. Allocation ceiling on the 120 000-verdict case, output included.
# --------------------------------------------------------------------------
class AllocMeter(torch.utils._python_dispatch.TorchDispatchMode):
    """Record the storage size of every tensor a call *newly allocates*.

    Any tensor the dispatcher returns is considered.  Aliases of caller-provided
    inputs (views, slices, a no-op ``.to()`` that hands back the same storage)
    are excluded, because they do not allocate; everything else is counted,
    including the returned mask.
    """

    def __init__(self):
        self.sizes = []
        self._caller_storages = set()

    def note_inputs(self, *values):
        for value in values:
            for t in _tensors_in(value):
                self._caller_storages.add(t.untyped_storage().data_ptr())

    def __torch_dispatch__(self, func, types, args=(), kwargs=None):
        out = func(*args, **(kwargs or {}))
        for t in _tensors_in(out):
            if t._base is not None:
                continue  # a view over existing storage
            if t.untyped_storage().data_ptr() in self._caller_storages:
                continue  # aliases a caller-provided tensor
            self.sizes.append(int(t.untyped_storage().nbytes()))
        return out

    @property
    def peak(self) -> int:
        return max(self.sizes) if self.sizes else 0


def _tensors_in(value):
    if isinstance(value, torch.Tensor):
        yield value
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from _tensors_in(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _tensors_in(item)


def _measure_alloc(fn, *inputs):
    """Run ``fn`` under the meter and return (peak allocation, output)."""
    meter = AllocMeter()
    meter.note_inputs(inputs)
    with meter:
        result = fn()
    return meter.peak, result


def check_allocation_ceiling():
    data, ref = B11.fixture(17, 1)
    peak, result = _measure_alloc(
        lambda: selection.inside_mask(data["x"], data["y"], data["polygon"]),
        data["x"], data["y"], data["polygon"],
    )
    output_bytes = int(result.untyped_storage().nbytes())
    observe(
        "alloc/120k-verdicts",
        peak <= ALLOC_LIMIT and output_bytes <= ALLOC_LIMIT and result.numel() == 120000,
        max_single_alloc_bytes=int(peak),
        limit_bytes=ALLOC_LIMIT,
        output_bytes=output_bytes,
        verdicts=int(result.numel()),
    )

    # A full-image batch must respect the ceiling too.
    one_x = data["x"][:1]
    one_y = data["y"][:1]
    one_p = data["polygon"][:1]
    peak1, _ = _measure_alloc(
        lambda: selection.inside_mask(one_x, one_y, one_p), one_x, one_y, one_p
    )
    observe(
        "alloc/single-image",
        peak1 <= ALLOC_LIMIT,
        max_single_alloc_bytes=int(peak1),
        limit_bytes=ALLOC_LIMIT,
    )

    # Halving the budget must shrink the working tensors, not be ignored.
    budget = 160 * 1024
    peak2, res2 = _measure_alloc(
        lambda: selection.inside_mask(
            data["x"], data["y"], data["polygon"], max_alloc_bytes=budget
        ),
        data["x"], data["y"], data["polygon"],
    )
    observe(
        "alloc/custom-budget-respected",
        peak2 <= budget and exact(res2, ref()),
        max_single_alloc_bytes=int(peak2),
        limit_bytes=budget,
        matches_reference=bool(exact(res2, ref())),
    )

    # The float64 path doubles the itemsize; chunking must follow.
    fx = data["x"].double() / 8.0
    fy = data["y"].double() / 8.0
    fp = data["polygon"].double() / 8.0
    peak3, res3 = _measure_alloc(
        lambda: selection.inside_mask(fx, fy, fp), fx, fy, fp
    )
    observe(
        "alloc/float64-path",
        peak3 <= ALLOC_LIMIT,
        max_single_alloc_bytes=int(peak3),
        limit_bytes=ALLOC_LIMIT,
    )

    # And the reordered path must stay inside the same ceiling.
    order = torch.arange(data["x"].shape[0]).flip(0)
    peak4, res4 = _measure_alloc(
        lambda: selection.inside_mask_ordered(
            data["x"], data["y"], data["polygon"], order, total=data["x"].shape[0]
        ),
        data["x"], data["y"], data["polygon"],
    )
    observe(
        "alloc/reordered-batch",
        peak4 <= ALLOC_LIMIT,
        max_single_alloc_bytes=int(peak4),
        limit_bytes=ALLOC_LIMIT,
    )

    # Reverse check: the naive one-shot formulation must exceed the ceiling, so
    # a passing measurement above is not vacuous.
    peak5, _ = _measure_alloc(
        lambda: _oneshot_signs(data["x"], data["y"], data["polygon"]),
        data["x"], data["y"], data["polygon"],
    )
    observe(
        "alloc/naive-oneshot-exceeds",
        peak5 > ALLOC_LIMIT,
        naive_max_single_alloc_bytes=int(peak5),
        limit_bytes=ALLOC_LIMIT,
    )


def _oneshot_signs(x, y, polygon):
    """A single-tensor-allocation formulation, kept only as a control."""
    xf = x.to(torch.int64)
    yf = y.to(torch.int64)
    nxt = torch.roll(polygon, -1, 1)
    dx = (nxt[..., 0] - polygon[..., 0]).unsqueeze(1)
    dy = (nxt[..., 1] - polygon[..., 1]).unsqueeze(1)
    X = xf.unsqueeze(-1)
    Y = yf.unsqueeze(-1)
    cross = dx * (Y - polygon[..., 1].unsqueeze(1)) - dy * (X - polygon[..., 0].unsqueeze(1))
    return ~((cross > 0).any(-1) & (cross < 0).any(-1))


# --------------------------------------------------------------------------
# 6. Speed: at most one tenth of the per-image reference on this machine.
# --------------------------------------------------------------------------
def check_speed(repeats=5):
    data, ref = B11.fixture(17, 1)

    def median_ms(fn, n):
        readings = []
        for _ in range(n):
            start = time.perf_counter_ns()
            fn()
            readings.append((time.perf_counter_ns() - start) / 1e6)
        readings.sort()
        return readings[len(readings) // 2]

    reference_ms = median_ms(ref, max(3, repeats))
    batch_ms = median_ms(
        lambda: selection.inside_mask(data["x"], data["y"], data["polygon"]), repeats
    )
    observe(
        "speed/120k-verdicts",
        batch_ms * SPEED_DIVISOR <= reference_ms,
        batch_ms=batch_ms,
        reference_ms=reference_ms,
        ratio=batch_ms / reference_ms,
        allowed_ratio=1.0 / SPEED_DIVISOR,
    )


# --------------------------------------------------------------------------
# 7. Reordered small batches must map verdicts back to their own image.
# --------------------------------------------------------------------------
def check_reorder():
    data, ref = B11.fixture(17, 1)
    x, y, polygon = data["x"], data["y"], data["polygon"]
    expected = ref()

    order = torch.arange(x.shape[0]).flip(0)  # a full reversal
    restored = selection.inside_mask_ordered(x, y, polygon, order, total=x.shape[0])
    observe(
        "reorder/full-reversal",
        exact(restored, expected) and restored.shape == expected.shape,
        mismatches=int((restored != expected).sum()),
    )

    local = selection.inside_mask(x[order], y[order], polygon[order])
    by_presented_row = exact(
        local, expected[order]
    ) and exact(local[order], restored)
    observe(
        "reorder/presented-order-rows",
        by_presented_row,
        presented_rows=int(order.numel()),
    )

    subset = torch.tensor([211, 7, 3, 199, 0, 42])
    restored_subset = selection.inside_mask_ordered(
        x[:], y[:], polygon[:], subset, total=x.shape[0]
    )
    rows_match = all(exact(restored_subset[i], expected[i]) for i in subset.tolist())
    observe(
        "reorder/subset-of-images",
        rows_match and restored_subset.shape[0] == x.shape[0],
        subset=subset.tolist(),
    )

    # Interleaved shuffle, verified row by row.
    gen = torch.Generator().manual_seed(777)
    shuffle = torch.randperm(x.shape[0], generator=gen)
    restored_shuffle = selection.inside_mask_ordered(
        x, y, polygon, shuffle, total=x.shape[0]
    )
    observe(
        "reorder/random-permutation",
        exact(restored_shuffle, expected),
        mismatches=int((restored_shuffle != expected).sum()),
    )

    # Small batch mid-way through a larger set: every row must still be its own.
    small_order = torch.tensor([12, 250 - 1, 4])
    small_restored = selection.inside_mask_ordered(
        x, y, polygon, small_order, total=x.shape[0], rows=2
    )
    observe(
        "reorder/multi-chunk-small-batch",
        all(exact(small_restored[i], expected[i]) for i in small_order.tolist()),
        order=small_order.tolist(),
    )


# --------------------------------------------------------------------------
# 8. Shape and validation behaviour.
# --------------------------------------------------------------------------
def check_shapes_and_errors():
    gen = torch.Generator().manual_seed(31)
    x1 = torch.randint(-5, 6, (1, 9), generator=gen)
    y1 = torch.randint(-5, 6, (1, 9), generator=gen)
    poly = torch.tensor([[0, 0], [4, 0], [4, 4], [0, 4]])

    one = selection.inside_mask(x1[0], y1[0], poly)
    observe(
        "shape/single-image-1d",
        one.shape == (9,) and exact(one, reference_mask(x1[0], y1[0], poly)),
        shape=list(one.shape),
    )

    xb = torch.randint(-5, 6, (5, 9), generator=gen)
    yb = torch.randint(-5, 6, (5, 9), generator=gen)
    got = selection.inside_mask(xb, yb, poly)
    observe(
        "shape/shared-polygon-batch",
        got.shape == (5, 9) and exact(got, reference_mask(xb, yb, poly)),
        shape=list(got.shape),
    )

    per_image = poly.expand(5, -1, -1).clone()
    got2 = selection.inside_mask(xb, yb, per_image)
    observe(
        "shape/per-image-polygons",
        got2.shape == (5, 9) and exact(got2, reference_mask(xb, yb, per_image)),
        shape=list(got2.shape),
    )

    targets = torch.empty(9, dtype=torch.bool)
    returned = selection.inside_mask(x1[0], y1[0], poly, out=targets)
    observe(
        "shape/out-buffer",
        returned is targets and exact(targets, reference_mask(x1[0], y1[0], poly)),
        values=targets.tolist(),
    )

    # An empty query set is legal and must not be mistaken for "inside".
    empty = selection.inside_mask(torch.empty(3, 0, dtype=torch.long), torch.empty(3, 0, dtype=torch.long), poly)
    observe("shape/empty-queries", empty.shape == (3, 0))

    rejected = []
    for label, thunk in (
        ("mismatched-x-y", lambda: selection.inside_mask(xb, yb[:, :8], poly)),
        ("bad-polygon-shape", lambda: selection.inside_mask(xb, yb, torch.zeros(4, 3, dtype=torch.long))),
        ("wrong-polygon-batch", lambda: selection.inside_mask(xb, yb, poly.expand(2, -1, -1))),
        ("order-out-of-range", lambda: selection.inside_mask_ordered(xb, yb, poly, [0, 9])),
        ("out-wrong-shape", lambda: selection.inside_mask(xb, yb, poly, out=torch.empty(9, dtype=torch.bool))),
    ):
        try:
            thunk()
        except (ValueError, IndexError, RuntimeError):
            rejected.append(label)
    observe("shape/invalid-inputs-rejected", len(rejected) == 5, rejected=rejected)


CHECKS = [
    check_reference_parity,
    check_batch_equals_per_image,
    check_boundary_structure,
    check_randomized_property,
    check_float_parity,
    check_allocation_ceiling,
    check_speed,
    check_reorder,
    check_shapes_and_errors,
]


def main() -> int:
    started = time.perf_counter_ns()
    for check in CHECKS:
        try:
            check()
        except Exception as exc:  # noqa: BLE001 - report, do not abort the run
            FAILURES.append(check.__name__)
            print(
                json.dumps(
                    {
                        "check": check.__name__,
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                        "traceback": traceback.format_exc(limit=3),
                    },
                    ensure_ascii=False,
                )
            )
    elapsed_ms = (time.perf_counter_ns() - started) / 1e6
    summary = {
        "checks": len(OBSERVATIONS),
        "failed": len(FAILURES),
        "failed_names": FAILURES,
        "elapsed_ms": round(elapsed_ms, 2),
        "ok": not FAILURES,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
