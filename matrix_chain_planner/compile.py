"""Compile a concrete :class:`TreeChoice` into an executable action sequence.

Compilation walks the choice tree in the requested child-evaluation order
and emits, for every internal node:

1. optional layout-conversion **copy** actions for operands whose available
   view layout differs from the layout the selected kernel triple needs;
2. the **mul** action carrying the kernel, MAC count and workspace.

Each action is then segmented and fed to
:func:`matrix_chain_planner.memory.build_memory_table`, which performs the
last-use release analysis and peak accounting.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .chain import LeafChoice, NodeChoice, TreeChoice, render_parenthesization, split_tree_key
from .memory import BufferEvent, build_memory_table
from .model import Layout, PlanRequest
from .result import Plan, StepInfo


@dataclass(frozen=True)
class Action:
    segment: int
    kind: str  # "copy" | "mul"
    step_id: str
    title: str
    interval: Optional[Tuple[int, int]]
    split: Optional[int]
    kernel_id: Optional[str]
    macs: int
    copy_elements: int
    workspace: int
    reads: Tuple[str, ...]
    born: Tuple[BufferEvent, ...]
    # Reporting metadata
    a_layout: Optional[Layout] = None
    b_layout: Optional[Layout] = None
    out_layout: Optional[Layout] = None
    source_layout: Optional[Layout] = None
    dest_layout: Optional[Layout] = None
    copied_side: Optional[str] = None
    output_buffer: Optional[str] = None
    available_layouts: Tuple[Optional[Layout], Optional[Layout]] = (None, None)


@dataclass
class ValueRef:
    """A value currently held in one backing buffer with a known layout."""

    buffer_id: str
    layout: Layout
    rows: int
    cols: int


class Compiler:
    def __init__(self, request: PlanRequest):
        self.request = request
        self.kernels: Dict[str, object] = {k.kernel_id: k for k in request.kernels}
        self.actions: List[Action] = []
        self._copy_counter = 0

    def compile(self, choice: TreeChoice) -> Tuple[List[Action], ValueRef]:
        ref = self._compile_node(choice)
        return self.actions, ref

    def _emit(self, **kwargs) -> None:
        self.actions.append(Action(segment=len(self.actions) + 1, **kwargs))

    def _compile_node(self, choice: TreeChoice) -> ValueRef:
        if isinstance(choice, LeafChoice):
            m = self.request.matrices[choice.index]
            return ValueRef(
                buffer_id=m.buffer_id,
                layout=choice.layout,
                rows=m.rows,
                cols=m.cols,
            )

        assert isinstance(choice, NodeChoice)
        dims = self.request.dims
        p, q, r = dims[choice.l], dims[choice.split], dims[choice.r]

        # Evaluate the chosen subtree first; the other side afterwards.  Both
        # child results are live before this node's copies/multiply.
        if choice.left_first:
            ref_l = self._compile_node(choice.left)
            ref_r = self._compile_node(choice.right)
        else:
            ref_r = self._compile_node(choice.right)
            ref_l = self._compile_node(choice.left)

        kernel = self.kernels.get(choice.kernel_id)
        if kernel is None:
            raise AssertionError(f"unknown kernel {choice.kernel_id!r}")
        la, lb, lc = choice.triple

        # Normalize operands with real copies when the available contiguous
        # layout does not match the kernel's required operand layout.
        op_l = self._normalize_operand(
            ref=ref_l, required=la, side="left", node=choice, shape=(p, q)
        )
        op_r = self._normalize_operand(
            ref=ref_r, required=lb, side="right", node=choice, shape=(q, r)
        )

        out_id = f"out:{choice.l}:{choice.r}"
        macs = p * q * r
        workspace = kernel.workspace_size(p, q, r)
        self._emit(
            kind="mul",
            step_id=f"mul[{choice.l},{choice.r})",
            title=f"multiply {self._interval_label(choice)} -> ({p},{r})",
            interval=(choice.l, choice.r),
            split=choice.split,
            kernel_id=choice.kernel_id,
            macs=macs,
            copy_elements=0,
            workspace=workspace,
            reads=(op_l.buffer_id, op_r.buffer_id),
            born=(BufferEvent(buffer_id=out_id, size=p * r, role="output"),),
            a_layout=la,
            b_layout=lb,
            out_layout=lc,
            output_buffer=out_id,
            available_layouts=(ref_l.layout, ref_r.layout),
        )
        return ValueRef(buffer_id=out_id, layout=lc, rows=p, cols=r)

    def _normalize_operand(
        self,
        ref: ValueRef,
        required: Layout,
        side: str,
        node: NodeChoice,
        shape: Tuple[int, int],
    ) -> ValueRef:
        if ref.layout is required:
            return ref
        rows, cols = shape
        size = rows * cols
        self._copy_counter += 1
        dst_id = f"copy:{node.l}:{node.r}:{side}"
        self._emit(
            kind="copy",
            step_id=f"copy[{node.l},{node.r}):{side}",
            title=(
                f"copy {side} operand of [{node.l},{node.r}) "
                f"{ref.layout.value}->{required.value} ({rows}x{cols})"
            ),
            interval=(node.l, node.r),
            split=node.split,
            kernel_id=None,
            macs=0,
            copy_elements=size,
            workspace=0,
            reads=(ref.buffer_id,),
            born=(BufferEvent(buffer_id=dst_id, size=size, role="copy"),),
            source_layout=ref.layout,
            dest_layout=required,
            copied_side=side,
        )
        return ValueRef(buffer_id=dst_id, layout=required, rows=rows, cols=cols)

    @staticmethod
    def _interval_label(node: NodeChoice) -> str:
        return f"[{node.l},{node.r}) split={node.split}"


def candidate_key(choice: TreeChoice) -> str:
    """Deterministic canonical key used for tie breaking."""
    if isinstance(choice, LeafChoice):
        return f"L{choice.index}:{choice.layout.value}"
    left_order = "L" if choice.left_first else "R"
    triple = "".join(x.value for x in choice.triple)
    return (
        f"N{choice.l}-{choice.r}k{choice.split}:{left_order}:"
        f"{choice.kernel_id}:{triple}({candidate_key(choice.left)}|"
        f"{candidate_key(choice.right)})"
    )


def compile_choice(request: PlanRequest, choice: TreeChoice) -> Plan:
    """Compile one choice tree into a fully evaluated :class:`Plan`."""
    compiler = Compiler(request)
    actions, root_ref = compiler.compile(choice)

    table = build_memory_table(request, actions)

    # Attach per-segment table numbers to step infos.
    seg_by_step = {seg.step_id: seg for seg in table.segments if seg.step_id is not None}
    steps: List[StepInfo] = []
    total_macs = 0
    total_copies = 0
    for action in actions:
        seg = seg_by_step[action.step_id]
        total_macs += action.macs
        total_copies += action.copy_elements
        steps.append(
            StepInfo(
                order=action.segment,
                kind=action.kind,
                step_id=action.step_id,
                title=action.title,
                interval=action.interval,
                split=action.split,
                kernel_id=action.kernel_id,
                macs=action.macs,
                copy_elements=action.copy_elements,
                workspace=action.workspace,
                reads=action.reads,
                born_buffer_ids=tuple(e.buffer_id for e in action.born),
                output_buffer=action.output_buffer,
                a_layout=action.a_layout,
                b_layout=action.b_layout,
                out_layout=action.out_layout,
                source_layout=action.source_layout,
                dest_layout=action.dest_layout,
                copied_side=action.copied_side,
                peak_in_segment=seg.peak_in_segment,
                live_after=seg.live_after,
            )
        )

    labels = tuple(m.label for m in request.matrices)
    parenthesization = render_parenthesization(_split_view(choice), labels)
    cost = request.weights.total(total_macs, total_copies)
    cap = request.memory_cap
    feasible = cap is None or table.peak <= cap

    sequence = tuple(a.step_id for a in actions)
    return Plan(
        request=request,
        choice=choice,
        parenthesization=parenthesization,
        labels=labels,
        steps=tuple(steps),
        memory_table=table,
        total_macs=total_macs,
        total_copy_elements=total_copies,
        cost=cost,
        peak_memory=table.peak,
        feasible=feasible,
        candidate_key=candidate_key(choice),
        execution_sequence=sequence,
    )


def _split_view(choice: TreeChoice):
    """Adapt a full choice tree to the SplitTree shape used by rendering."""
    from .chain import SplitLeaf, SplitNode

    if isinstance(choice, LeafChoice):
        return SplitLeaf(index=choice.index)
    return SplitNode(
        l=choice.l,
        r=choice.r,
        split=choice.split,
        left=_split_view(choice.left),
        right=_split_view(choice.right),
    )


def choice_split_key(choice: TreeChoice) -> Tuple:
    """Key of just the parenthesization shape (ignores decisions)."""
    return split_tree_key(_split_view(choice))
