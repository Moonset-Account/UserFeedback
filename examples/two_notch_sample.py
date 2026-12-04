#!/usr/bin/env python3
"""Run the canonical <=16-vertex two-notch publishing sample.

Usage (from the repository root)::

    python3 examples/two_notch_sample.py

The script is self-contained: it only uses the standard library and the
``vector_boundary`` package shipped next to this ``examples`` directory.
It prints the chosen unique version and exits with status 0 when all
required containment / hole / passage-connectivity checks hold.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vector_boundary import publish_boundary  # noqa: E402
from vector_boundary.connectivity import point_in_solid, point_public  # noqa: E402
from vector_boundary.geometry import point_in_ring, polygon_contains_polygon  # noqa: E402
from vector_boundary.samples import headline_two_notch_sample  # noqa: E402


def main() -> int:
    sample = headline_two_notch_sample()
    print(f"Sample: {sample.name} -- {sample.description}")
    print(f"Outer ring vertices: {len(sample.outer)} (<= 16)")

    result = publish_boundary(
        sample.outer,
        holes=sample.holes,
        passages=sample.passages,
        observations=sample.observations,
        max_vertices=sample.max_vertices,
    )
    print(result.summary())
    print("chosen outer ring:", result.outer)
    print("chosen indices    :", list(result.outer_indices))

    # Independent re-verification of the three required properties.
    ok = True
    checks = []

    containment = polygon_contains_polygon(result.outer, result.original_outer)
    checks.append(("confidential ring contained in published fence", containment))
    ok &= containment

    holes_ok = all(polygon_contains_polygon(result.outer, h) for h in result.holes)
    checks.append(("all inner holes retained inside fence", holes_ok))
    ok &= holes_ok

    obs_ok = all(
        point_public(o, result.outer, result.holes)
        and not point_in_solid(o, result.outer, result.holes)
        for o in result.observations
    )
    checks.append(("public observation points not swallowed", obs_ok))
    ok &= obs_ok

    passage_ok = all(r.ok and r.connected for r in result.passage_reports)
    checks.append(("both passage ends connected through public corridor", passage_ok))
    ok &= passage_ok

    # The aggressive full-straightening candidates must be rejected globally.
    from vector_boundary import enumerate_candidates

    all_cands = enumerate_candidates(
        sample.outer,
        holes=sample.holes,
        passages=sample.passages,
        observations=sample.observations,
        max_vertices=sample.max_vertices,
    )
    for label, drop in (
        ("straighten notch A only", {8, 9}),
        ("straighten notch B only", {4, 5}),
        ("straighten both notches", {4, 5, 8, 9}),
    ):
        idx = tuple(i for i in range(len(sample.outer)) if i not in drop)
        target = next(c for c in all_cands if c.indices == idx)
        status = "LEGAL" if target.legal else f"rejected ({','.join(target.rejection_reasons)})"
        print(f"  candidate {label:28s} idx={idx} -> {status}")

    print("\nVerification checks:")
    for name, passed in checks:
        print(f"  [{'PASS' if passed else 'FAIL'}] {name}")
    print("\nRESULT:", "ALL CHECKS PASSED" if ok else "CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
