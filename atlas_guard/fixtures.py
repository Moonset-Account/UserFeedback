"""Deterministic synthetic scenarios used by the test-suite and examples.

These builders encode the task's canonical acceptance layout
(finest level clean, the one-mip-shrunk level overflowing) plus focused
boundary / interleaving / repair cases.  All coordinates are exact rationals.
"""

from __future__ import annotations

from .geometry import Affine2D, Rect
from .model import (
    FreeRect,
    Layout,
    LevelSpec,
    Placement,
    ReplicaBand,
    SampleSpec,
    WeightRange,
)

# Convenience maps ---------------------------------------------------------


def uv_map(x: int, y: int, w: int, h: int) -> Affine2D:
    """UV [0,1]^2 -> center space for a rect at (x, y, w, h)."""
    return Affine2D.uv_center_map(Rect(x, y, w, h))


# Canonical acceptance layout ---------------------------------------------
#
# L0 (finest, 8x4): tenant-a's public_a owns the left 4x4 block, tenant-b's
# public_b owns the right 4x4 block.  All four allowed samples map strictly
# inside public_a's L0 rectangle -> L0 is clean.
#
# L1 (one mip shrink, atlas 6x3): public_a's block shrank to (0,0,2,2) and
# public_b sits at (4,0,2,2); the (2,0,2,2) gap is a supplied free rectangle.
# The level-1 affine map keeps the level-0 x-scale (4 instead of 2), so the
# same rational coordinates land on the gap columns 2/3 (and exact-boundary
# points reach column 2).  Every L1 violation reads the uninitialized gap.
# The gap free rect is exactly the band destination that makes repair optimal.


def canonical_acceptance_layout() -> Layout:
    levels = [LevelSpec(0, 8, 4), LevelSpec(1, 6, 3)]

    placements = [
        Placement("public_a", "tenant-a", 0, Rect(0, 0, 4, 4), "direct"),
        Placement("public_b", "tenant-b", 0, Rect(4, 0, 4, 4), "direct"),
        Placement("public_a", "tenant-a", 1, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 1, Rect(4, 0, 2, 2), "direct"),
    ]

    free_rects = [
        FreeRect("free-gap", 1, Rect(2, 0, 2, 2)),
        FreeRect("free-bottom-strip", 1, Rect(0, 2, 6, 1)),
    ]

    map_l0 = uv_map(0, 0, 4, 4)
    # Deliberately mismatched L1 x-scale (4) with correct L1 y-scale (2).
    map_l1_bad_x = Affine2D.create(
        a=4, b=0, e="-1/2",
        c=0, d=2, f="-1/2",
    )

    coords = [
        ("sample-qa", "1/4", "1/2"),
        ("sample-q34", "3/4", "1/2"),
        ("sample-v14", "1/2", "1/4"),
        ("sample-v34", "1/2", "3/4"),
    ]
    samples = [
        SampleSpec(
            sample_id=sid,
            texture_id="public_a",
            coord=(u, v),
            maps={0: map_l0, 1: map_l1_bad_x},
        )
        for sid, u, v in coords
    ]

    return Layout(
        levels=levels,
        placements=placements,
        samples=samples,
        free_rects=free_rects,
        name="canonical-acceptance (L0 clean / L1 overflow into free gap)",
    )


# Clean normal layout ------------------------------------------------------


def clean_layout() -> Layout:
    """Two tenants packed with interior-only samples and consistent maps."""
    levels = [LevelSpec(0, 8, 4), LevelSpec(1, 4, 2)]
    placements = [
        Placement("public_a", "tenant-a", 0, Rect(0, 0, 4, 4), "direct"),
        Placement("public_b", "tenant-b", 0, Rect(4, 0, 4, 4), "direct"),
        Placement("public_a", "tenant-a", 1, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 1, Rect(2, 0, 2, 2), "direct"),
    ]
    samples = [
        SampleSpec(
            "a-center", "public_a", ("1/2", "1/2"),
            maps={0: uv_map(0, 0, 4, 4), 1: uv_map(0, 0, 2, 2)},
        ),
        SampleSpec(
            "a-q", "public_a", ("1/4", "1/4"),
            maps={0: uv_map(0, 0, 4, 4), 1: uv_map(0, 0, 2, 2)},
        ),
        SampleSpec(
            "b-center", "public_b", ("1/2", "1/2"),
            maps={0: uv_map(4, 0, 4, 4), 1: uv_map(2, 0, 2, 2)},
        ),
    ]
    return Layout(levels, placements, samples, [], name="clean-normal")


# Cross-tenant collision with no repair slot -------------------------------


def cross_tenant_unrepairable_layout() -> Layout:
    """An edge sample at L1 straddles into public_b; no free rect exists."""
    levels = [LevelSpec(0, 4, 2), LevelSpec(1, 4, 2)]
    placements = [
        Placement("public_a", "tenant-a", 0, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 0, Rect(2, 0, 2, 2), "direct"),
        Placement("public_a", "tenant-a", 1, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 1, Rect(2, 0, 2, 2), "direct"),
    ]
    samples = [
        SampleSpec(
            "a-edge-u1", "public_a", ("1", "1/2"),
            maps={0: uv_map(0, 0, 2, 2), 1: uv_map(0, 0, 2, 2)},
        ),
    ]
    return Layout(levels, placements, samples, [], name="cross-tenant-no-free")


# Move-block fixture: mapping targets a free slot while rect is misplaced ---


def move_block_layout() -> Layout:
    """L1 maps of public_a address the free rect (4,0,2,2), not its placed
    rect at (0,0,2,2).  Moving the whole block to the free slot makes every
    fixed-map read land inside the block."""
    levels = [LevelSpec(0, 4, 2), LevelSpec(1, 6, 2)]
    placements = [
        Placement("public_a", "tenant-a", 0, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 0, Rect(2, 0, 2, 2), "direct"),
        Placement("public_a", "tenant-a", 1, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 1, Rect(2, 0, 2, 2), "direct"),
    ]
    free_rects = [
        FreeRect("free-target", 1, Rect(4, 0, 2, 2)),
        FreeRect("free-bottom", 1, Rect(0, 2, 6, 1)),
    ]
    map_l0 = uv_map(0, 0, 2, 2)
    map_l1_target = uv_map(4, 0, 2, 2)  # frame of the desired free slot
    samples = [
        SampleSpec("mv-mid", "public_a", ("1/2", "1/2"),
                  maps={0: map_l0, 1: map_l1_target}),
        SampleSpec("mv-q", "public_a", ("1/4", "1/2"),
                  maps={0: map_l0, 1: map_l1_target}),
        SampleSpec("mv-q3", "public_a", ("3/4", "1/2"),
                  maps={0: map_l0, 1: map_l1_target}),
    ]
    return Layout(levels, placements, samples, free_rects, name="move-block-misplaced")


# Mip interpolation fixture -------------------------------------------------


def mip_interpolation_layout() -> Layout:
    """L0 map is a single-center read; L1 map straddles into tenant-b.
    Weight ranges mark both levels as potentially non-zero."""
    levels = [LevelSpec(0, 4, 2), LevelSpec(1, 4, 2)]
    placements = [
        Placement("public_a", "tenant-a", 0, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 0, Rect(2, 0, 2, 2), "direct"),
        Placement("public_a", "tenant-a", 1, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 1, Rect(2, 0, 2, 2), "direct"),
    ]
    # q=(1,1/2) mapped exactly onto the center of L0 texel (1,1), which is
    # inside public_a's L0 rect (0,0,2,2): px = u = 1, py = 2v = 1.
    map_l0_center = Affine2D.create(a=1, b=0, e=0, c=0, d=2, f=0)
    map_l1_edge = uv_map(0, 0, 2, 2)
    sample = SampleSpec(
        "mip-blend", "public_a", ("1", "1/2"),
        maps={0: map_l0_center, 1: map_l1_edge},
        weight_ranges={0: WeightRange(0, 1), 1: WeightRange(0, 1)},
    )
    return Layout(levels, placements, [sample], [], name="mip-interpolation")


# Edge-rule fixture: same raw geometry as the cross-tenant case but the
# texture declares clamp-to-edge, so neighbors resolve to own edge texels.


def edge_rule_layout(rule: str) -> Layout:
    base = cross_tenant_unrepairable_layout()
    placements = [
        Placement(p.texture_id, p.tenant_id, p.level, p.rect,
                  edge_rule=rule if p.texture_id == "public_a" else p.edge_rule)
        for p in base.placements
    ]
    return Layout(
        levels=base.levels, placements=placements, samples=base.samples,
        free_rects=[], name=f"edge-rule-{rule}",
    )


# Pre-existing replica band at the finest level ----------------------------


def existing_band_layout() -> Layout:
    """Finest L0 already carries a copied right edge band (col x=2) for
    public_a, so the u=1 boundary sample reads only tenant-a cells.  On the
    one-mip-shrunk L1 the band is missing and public_b is packed directly
    against public_a (x=2), so the same edge sample reads tenant-b."""
    levels = [LevelSpec(0, 6, 2), LevelSpec(1, 4, 2)]
    placements = [
        Placement("public_a", "tenant-a", 0, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 0, Rect(4, 0, 2, 2), "direct"),
        Placement("public_a", "tenant-a", 1, Rect(0, 0, 2, 2), "direct"),
        Placement("public_b", "tenant-b", 1, Rect(2, 0, 2, 2), "direct"),
    ]
    replicas = [
        ReplicaBand("public_a", "tenant-a", 0, Rect(2, 0, 1, 2), side="right"),
    ]
    edge_map = uv_map(0, 0, 2, 2)
    sample = SampleSpec(
        "sample-edge-u1", "public_a", ("1", "1/2"),
        maps={0: edge_map, 1: edge_map},
    )
    return Layout(
        levels, placements, [sample], [], replicas=replicas,
        name="existing-fine-band-missing-coarse-band",
    )
