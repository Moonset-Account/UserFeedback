"""Deterministic local synthetic scenarios used by tests and the README demo."""

from __future__ import annotations

from .model import (
    BrushOperation,
    EraseOperation,
    GridSpec,
    PublicationPolicy,
    Stroke,
    VersionNode,
    VersionTree,
)


def permission_branch_tree() -> tuple[VersionTree, PublicationPolicy]:
    """Redaction + actual-erase-hit + same-picture/different-undo branches.

    Layout (row y=1; '.' empty):

    * v1 draws permitted ``a-base`` at x=0,1.
    * v2 draws revoked ``b-revoked`` at x=1,2.
    * v3 draws permitted ``a-cover`` at x=1,2 above the revoked stroke.
    * v4 erases x=1,2 on the main branch and hits all three source strokes.
    * v5 is a branch from v1; erasing x=1 there hits only ``a-base``.

    v4 and v5 have the same public picture (only the blue dot at (0,1)), but
    undoing v4 exposes the public cover layer while undoing v5 exposes only
    the common base layer.
    """

    grid = GridSpec(8, 4)
    nodes = (
        VersionNode("v0", None, None),
        VersionNode(
            "v1",
            "v0",
            BrushOperation(
                "op-a-base",
                Stroke("a-base", "alice", ((0, 1), (1, 1)), "#1f77b4"),
            ),
        ),
        VersionNode(
            "v2",
            "v1",
            BrushOperation(
                "op-b-revoked",
                Stroke("b-revoked", "bob", ((1, 1), (2, 1)), "#d62728"),
            ),
        ),
        VersionNode(
            "v3",
            "v2",
            BrushOperation(
                "op-a-cover",
                Stroke("a-cover", "alice", ((1, 1), (2, 1)), "#2ca02c"),
            ),
        ),
        VersionNode(
            "v4",
            "v3",
            EraseOperation("op-erase-main", "carol", ((1, 1), (2, 1))),
        ),
        VersionNode(
            "v5",
            "v1",
            EraseOperation("op-erase-branch", "carol", ((1, 1),)),
        ),
    )
    tree = VersionTree(grid=grid, nodes=nodes, root_id="v0")
    policy = PublicationPolicy.revoke("b-revoked")
    return tree, policy


def same_picture_branch_tree() -> VersionTree:
    """Two branches with identical tip pictures but different undo layers.

    Both branches share a common black dot at ``(2, 0)``.  The left branch draws
    blue dots at x=0,1 and then erases them; the right branch draws orange dots
    at x=4,5 and then erases them.  Both tips therefore contain only the common
    dot.  Undoing the terminal eraser exposes the branch-specific public layer.
    """

    grid = GridSpec(6, 2)
    nodes = (
        VersionNode("root", None, None),
        VersionNode(
            "common",
            "root",
            BrushOperation(
                "op-common-dot",
                Stroke("common-dot", "alice", ((2, 0),), "#000000"),
            ),
        ),
        VersionNode(
            "left-lower",
            "common",
            BrushOperation(
                "op-left-lower",
                Stroke("left-layer", "alice", ((0, 0), (1, 0)), "#1f77b4"),
            ),
        ),
        VersionNode(
            "left-tip",
            "left-lower",
            EraseOperation("op-left-clean", "carol", ((0, 0), (1, 0))),
        ),
        VersionNode(
            "right-lower",
            "common",
            BrushOperation(
                "op-right-lower",
                Stroke("right-layer", "bob", ((4, 0), (5, 0)), "#ff7f0e"),
            ),
        ),
        VersionNode(
            "right-tip",
            "right-lower",
            EraseOperation("op-right-clean", "carol", ((4, 0), (5, 0))),
        ),
    )
    return VersionTree(grid=grid, nodes=nodes, root_id="root")


def twelve_version_chain() -> VersionTree:
    """A root plus eleven brush versions: the stated maximum boundary."""

    grid = GridSpec(12, 3)
    nodes = [VersionNode("v0", None, None)]
    for index in range(1, 12):
        x = index - 1
        nodes.append(
            VersionNode(
                f"v{index}",
                f"v{index - 1}",
                BrushOperation(
                    f"op-{index}",
                    Stroke(
                        f"stroke-{index}",
                        "alice" if index % 2 else "bob",
                        ((x, index % 3), (x + 1, index % 3)),
                        "#000000" if index % 2 else "#444444",
                    ),
                ),
            )
        )
    return VersionTree(grid=grid, nodes=tuple(nodes), root_id="v0")


def branching_cost_tree() -> VersionTree:
    """A small shared-prefix tree with a branch and enough cells for codecs."""

    grid = GridSpec(16, 8)
    nodes = (
        VersionNode("root", None, None),
        VersionNode(
            "common-1",
            "root",
            BrushOperation(
                "op-common-1",
                Stroke(
                    "common-1",
                    "alice",
                    tuple((x, 1) for x in range(0, 8)),
                    "#1f77b4",
                ),
            ),
        ),
        VersionNode(
            "common-2",
            "common-1",
            BrushOperation(
                "op-common-2",
                Stroke(
                    "common-2",
                    "alice",
                    tuple((x, 2) for x in range(2, 12)),
                    "#2ca02c",
                ),
            ),
        ),
        VersionNode(
            "branch-a-1",
            "common-2",
            BrushOperation(
                "op-a-1",
                Stroke("branch-a-1", "bob", ((0, 5), (1, 5), (2, 5)), "#d62728"),
            ),
        ),
        VersionNode(
            "branch-a-2",
            "branch-a-1",
            EraseOperation("op-a-erase", "bob", ((1, 5),)),
        ),
        VersionNode(
            "branch-b-1",
            "common-2",
            BrushOperation(
                "op-b-1",
                Stroke(
                    "branch-b-1",
                    "carol",
                    tuple((x, 6) for x in range(4, 14)),
                    "#9467bd",
                ),
            ),
        ),
        VersionNode(
            "branch-b-2",
            "branch-b-1",
            BrushOperation(
                "op-b-2",
                Stroke("branch-b-2", "carol", ((13, 6), (14, 6), (15, 6)), "#8c564b"),
            ),
        ),
    )
    return VersionTree(grid=grid, nodes=nodes, root_id="root")
