"""Local synthetic scenarios used by the test-suite and the CLI demo.

These are hand-built chains with no external data.  The headline scenario
``remote_view_trap`` is the case the task asks to cover: the multiply-cheapest
parenthesizations are not executable under the memory cap because the
underlying buffer shared by the two endpoint views (a transpose alias) has to
be retained until a late step.
"""

from __future__ import annotations

from typing import Optional

from .model import CostWeights, KernelSpec, Layout, MatrixInput, PlanRequest


def universal_kernel(kernel_id: str = "k-universal", workspace: int = 0) -> KernelSpec:
    """A kernel accepting every (A, B, C) layout triple."""
    triples = frozenset(
        (la, lb, lc)
        for la in Layout
        for lb in Layout
        for lc in Layout
    )
    return KernelSpec(kernel_id, triples, workspace=workspace, label="universal")


def trap_kernel() -> KernelSpec:
    """Two-triple kernel sufficient for every zero-copy path of the trap.

    ``RRR`` handles row-major operands/output; ``(ROW, COL, ROW)`` handles a
    column-major transpose view (the A3 alias) as the B operand while the
    accumulated left operand and the output stay row-major.
    """
    r = Layout.ROW_MAJOR
    f = Layout.COL_MAJOR
    return KernelSpec(
        "k-trap",
        frozenset({(r, r, r), (r, f, r)}),
        workspace=0,
        label="trap-kernel",
    )


def remote_view_trap_request(
    memory_cap: Optional[int] = 45,
    *,
    weights: Optional[CostWeights] = None,
    restricted_views: bool = True,
    universal: bool = False,
) -> PlanRequest:
    """Canonical remote-view retention trap.

    Dimension sequence ``[2, 3, 5, 3, 2]`` (four matrices)::

        A0 = (2,3)  buffer B0  row-major view
        A1 = (3,5)  buffer B1
        A2 = (5,3)  buffer B2
        A3 = (3,2)  buffer B0  <- transpose (column-major) view of A0's buffer

    The endpoint restriction (``restricted_views=True``, the default) makes
    the transpose relationship explicit: A0 is only available row-major and
    A3 only as the column-major transpose view; the universal kernel accepts
    every layout triple so zero-copy schedules still exist.

    Unique initial buffers: B0=6, B1=15, B2=15 -> 36 elements.

    MAC-only optimum (cost 72) is the pair of deep parenthesizations::

        (A0*(A1*(A2*A3)))  and  (((A0*A1)*A2)*A3)

    both of which have a best achievable peak of 46 because the remote B0
    view stays live through a large collision.  The two parenthesizations
    with MAC cost 75::

        (A0*((A1*A2)*A3))  and  ((A0*(A1*A2))*A3)

    release B0 earlier and reach peak 45.  A cap of 45 therefore admits the
    cost-75 plans but rejects every MAC-optimal tree.
    """
    if restricted_views:
        a0_layouts = frozenset({Layout.ROW_MAJOR})
        a3_layouts = frozenset({Layout.COL_MAJOR})
        middle = frozenset({Layout.ROW_MAJOR, Layout.COL_MAJOR})
    else:
        both = frozenset({Layout.ROW_MAJOR, Layout.COL_MAJOR})
        a0_layouts = both
        a3_layouts = both
        middle = both

    matrices = (
        MatrixInput(0, 2, 3, "B0", a0_layouts, name="A0"),
        MatrixInput(1, 3, 5, "B1", middle, name="A1"),
        MatrixInput(2, 5, 3, "B2", middle, name="A2"),
        MatrixInput(3, 3, 2, "B0", a3_layouts, name="A3"),
    )
    kernel = universal_kernel() if universal else trap_kernel()
    kernels = (kernel,)
    return PlanRequest(
        matrices,
        kernels=kernels,
        memory_cap=memory_cap,
        weights=weights or CostWeights(),
    )


def simple_chain_request(memory_cap: Optional[int] = None) -> PlanRequest:
    """A plain two-matrix chain used for the most basic accounting tests."""
    matrices = (
        MatrixInput(0, 4, 6, "B0", frozenset({Layout.ROW_MAJOR}), name="A0"),
        MatrixInput(1, 6, 2, "B1", frozenset({Layout.ROW_MAJOR}), name="A1"),
    )
    kernel = KernelSpec(
        "k-row",
        frozenset({(Layout.ROW_MAJOR, Layout.ROW_MAJOR, Layout.ROW_MAJOR)}),
        workspace=lambda p, q, r: 2 * q,
    )
    return PlanRequest(matrices, kernels=(kernel,), memory_cap=memory_cap)


def layout_copy_request() -> PlanRequest:
    """Chain where the only kernel wants column-major A but A0 is row-only.

    Forces one real layout-conversion copy with an exactly predictable size.
    """
    matrices = (
        MatrixInput(0, 2, 4, "B0", frozenset({Layout.ROW_MAJOR}), name="A0"),
        MatrixInput(1, 4, 3, "B1", frozenset({Layout.ROW_MAJOR, Layout.COL_MAJOR}), name="A1"),
    )
    kernel = KernelSpec(
        "k-fa",
        frozenset({(Layout.COL_MAJOR, Layout.ROW_MAJOR, Layout.ROW_MAJOR)}),
        workspace=0,
    )
    return PlanRequest(matrices, kernels=(kernel,), memory_cap=None)


def interleaving_chain_request(memory_cap: Optional[int] = 51) -> PlanRequest:
    """Five-matrix chain with an endpoint alias and tight cap (interleaving).

    Dimension sequence ``[2, 3, 3, 5, 3, 2]``::

        A0=(2,3) B0  A1=(3,3) B1  A2=(3,5) B2
        A3=(5,3) B3  A4=(3,2) B0  (transpose alias of A0)

    Initial unique buffers: B0=6, B1=9, B2=15, B3=15 -> 45 elements.
    The three MAC-optimal parenthesizations (MAC=90) have best peak 52;
    the parenthesization ``((A0*A1)*((A2*A3)*A4))`` (MAC=93) reaches 51 by
    merging the two large middle matrices A2/A3 in one early step and
    releasing B2/B3 together.  A cap of 51 is the inclusive boundary.
    All views are row-major and the single kernel supports only RRR, so the
    search exercises parenthesization + child-order interleaving without
    layout-copy noise.
    """
    r = frozenset({Layout.ROW_MAJOR})
    matrices = (
        MatrixInput(0, 2, 3, "B0", r, name="A0"),
        MatrixInput(1, 3, 3, "B1", r, name="A1"),
        MatrixInput(2, 3, 5, "B2", r, name="A2"),
        MatrixInput(3, 5, 3, "B3", r, name="A3"),
        MatrixInput(4, 3, 2, "B0", r, name="A4"),
    )
    kernel = KernelSpec(
        "k-rrr",
        frozenset({(Layout.ROW_MAJOR, Layout.ROW_MAJOR, Layout.ROW_MAJOR)}),
        workspace=0,
    )
    return PlanRequest(matrices, kernels=(kernel,), memory_cap=memory_cap)


def order_contrast_request() -> PlanRequest:
    """n=4 balanced chain used to contrast the two root child orders.

    Dims ``[2, 3, 5, 3, 2]`` with A0/A3 sharing B0; single RRR kernel and
    row-only views keep every candidate copy-free.
    """
    r = frozenset({Layout.ROW_MAJOR})
    matrices = (
        MatrixInput(0, 2, 3, "B0", r, name="A0"),
        MatrixInput(1, 3, 5, "B1", r, name="A1"),
        MatrixInput(2, 5, 3, "B2", r, name="A2"),
        MatrixInput(3, 3, 2, "B0", r, name="A3"),
    )
    kernel = KernelSpec(
        "k-rrr",
        frozenset({(Layout.ROW_MAJOR, Layout.ROW_MAJOR, Layout.ROW_MAJOR)}),
        workspace=0,
    )
    return PlanRequest(matrices, kernels=(kernel,), memory_cap=None)
