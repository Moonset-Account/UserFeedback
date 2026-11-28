"""Cross-check review_authentication by brute-forcing every fine-grained real
instant consistent with each synthetic observation.

The grid step is 0.01 s (finer than the 0.1 s issuer tick), so every boundary
inclusivity configuration is exercised on both sides of each boundary.

Run from the workspace root:
    PYTHONPATH=. python3 -I scripts/verify_bruteforce.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from federated_time import (  # noqa: E402
    BoundaryKind,
    Observation,
    Segment,
    Verdict,
    bucket_allowed_interval,
    review_authentication,
    skew_to_deciseconds,
)

STEP_DS = 0.1  # grid points in deciseconds (0.01 s)


def _grid_points(lo_ds: float, hi_ds: float, lo_in: bool, hi_in: bool) -> list[float]:
    """Enumerate grid points that genuinely belong to the given interval."""
    points: list[float] = []
    t = lo_ds
    while t <= hi_ds + 1e-12:
        at_lo = abs(t - lo_ds) < 1e-12
        at_hi = abs(t - hi_ds) < 1e-12
        if at_lo and not lo_in:
            pass
        elif at_hi and not hi_in:
            pass
        else:
            points.append(round(t, 6))
        t += STEP_DS
    return points


def _point_in_window(t: float, window) -> bool:
    if window.is_empty:
        return False
    if t == window.lo:
        return window.lo_inclusive
    if t == window.hi:
        return window.hi_inclusive
    return window.lo < t < window.hi


def main() -> int:
    rng_cases: list[tuple[int, int, bool, int, float]] = [
        # (nb_ds, na_ds, na_inclusive, bucket_second, skew_seconds)
        (100, 200, False, 20, 0.0),   # bucket starts on excluded expiry
        (100, 200, True, 20, 0.0),    # bucket starts on included expiry
        (100, 200, False, 19, 0.0),   # bucket ends at excluded expiry
        (100, 200, True, 19, 0.0),    # bucket ends at included expiry
        (100, 200, False, 9, 0.0),    # bucket ends at included not-before
        (100, 200, False, 15, 0.0),   # interior bucket
        (100, 200, False, 5, 0.0),    # fully before
        (100, 200, False, 25, 0.0),   # fully after
        (100, 200, False, 20, 0.5),   # skew across excluded expiry
        (100, 200, True, 20, 0.5),    # skew across included expiry
        (100, 200, False, 9, 0.5),    # skew across not-before
        (100, 200, False, 19, 0.5),   # skew across not-after
        (100, 200, False, 10, 1.5),   # large skew across not-before
        (100, 200, False, 18, 1.5),   # large skew across not-after
        (100, 200, False, 21, 0.5),   # skew keeps it fully invalid
        (100, 300, False, 15, 2.0),   # interior survives large skew
        (200, 200, True, 20, 0.0),    # zero-length inclusive window point
        (200, 200, False, 20, 0.0),   # zero-length exclusive window
    ]

    failures = 0
    for idx, (nb, na, na_in, bucket, skew) in enumerate(rng_cases, start=1):
        seg = Segment(f"s{idx}", nb, na, na_in)
        obs = Observation(f"s{idx}", bucket, f"case-{idx}")
        result = review_authentication([seg], [obs], skew)
        review = result.observation_reviews[0]

        skew_ds = skew_to_deciseconds(skew)
        allowed = bucket_allowed_interval(bucket, skew_ds)
        window = seg.window()
        points = _grid_points(
            allowed.lo, allowed.hi, allowed.lo_inclusive, allowed.hi_inclusive
        )
        membership = [_point_in_window(t, window) for t in points]
        all_valid = all(membership)
        none_valid = not any(membership)

        if all_valid:
            expected = Verdict.CERTAIN_VALID
        elif none_valid:
            expected = Verdict.CERTAIN_INVALID
        else:
            expected = Verdict.BOUNDARY_PENDING

        status = "ok" if result.verdict == expected else "MISMATCH"
        if result.verdict != expected:
            failures += 1
        print(
            f"case {idx:02d}: window=({nb},{na},{na_in}) bucket={bucket} "
            f"skew={skew} -> {result.verdict.value:16s} expected={expected.value:16s} "
            f"grid={len(points)} valid={sum(membership)} [{status}]"
        )

        # Pending cases must report at least one boundary source and a
        # non-empty credible interval.
        if expected == Verdict.BOUNDARY_PENDING:
            if not review.boundary_sources:
                print("  !! pending verdict without boundary source")
                failures += 1
            if review.credible_interval is None or review.credible_interval.is_empty:
                print("  !! pending verdict without credible interval")
                failures += 1
            kinds = {s.kind for s in review.boundary_sources}
            # Independently recompute which boundaries sit inside the span.
            if allowed.lo < window.lo < allowed.hi or (
                (allowed.lo == window.lo or allowed.hi == window.lo)
                and window.lo in points
            ):
                if BoundaryKind.NOT_BEFORE not in kinds:
                    print("  !! missing NOT_BEFORE source")
                    failures += 1
            if allowed.lo < window.hi < allowed.hi or (
                (allowed.lo == window.hi or allowed.hi == window.hi)
                and window.hi in points
            ):
                if BoundaryKind.NOT_AFTER not in kinds:
                    print("  !! missing NOT_AFTER source")
                    failures += 1

        if expected == Verdict.CERTAIN_VALID and review.credible_interval is None:
            print("  !! valid verdict missing credible interval")
            failures += 1

    # Multi-segment renewal isolation brute force.
    segments = [
        Segment("A", 100, 200, False),
        Segment("B", 250, 300, True),
    ]
    for seg_id, bucket in (("A", 24), ("A", 26), ("B", 26), ("B", 30)):
        result = review_authentication(
            segments, [Observation(seg_id, bucket, "x")], 0.0
        )
        review = result.observation_reviews[0]
        window = next(s.window() for s in segments if s.segment_id == seg_id)
        allowed = bucket_allowed_interval(bucket, 0)
        points = _grid_points(allowed.lo, allowed.hi, True, False)
        membership = [_point_in_window(t, window) for t in points]
        expected = (
            Verdict.CERTAIN_VALID
            if all(membership)
            else Verdict.CERTAIN_INVALID
            if not any(membership)
            else Verdict.BOUNDARY_PENDING
        )
        status = "ok" if result.verdict == expected else "MISMATCH"
        if result.verdict != expected:
            failures += 1
        print(
            f"renewal seg={seg_id} bucket={bucket} -> "
            f"{result.verdict.value:16s} expected={expected.value:16s} [{status}]"
        )

    print()
    if failures:
        print(f"BRUTEFORCE FAILED: {failures} mismatch(es)")
        return 1
    print("BRUTEFORCE OK: all verdicts match exhaustive grid membership")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
