"""Exhaustive minimum-byte expression search for at most twelve versions.

The search considers, for every version node:

* ``delta``: encode the compiled public edge operation;
* ``keyframe``: encode the complete public layer state at that node;
* ``inherit``: for a redacted/no-effect edge, emit no transition payload.

It also considers compact renumbering versus source ids and always applies the
cheapest coordinate codec to each independent coordinate sequence.  Adjacent
delta edges are merged into path blocks whenever that reduces framing overhead;
with non-negative prices merging can never increase cost.
"""

from __future__ import annotations

from itertools import product
from typing import TYPE_CHECKING, Iterable

from .costs import ByteCostTable, default_cost_table
from .model import VersionTree
from .plan import (
    MODE_DELTA,
    MODE_INHERIT,
    MODE_KEYFRAME,
    BlockPlan,
    CoordinateUnit,
    ExpressionPlan,
    OptimizationResult,
)
from .replay import PublicBrushStep, PublicEraseStep, PublicRedactedStep, step_is_noop

if TYPE_CHECKING:
    from .replay import CompiledPublication

MAX_VERSIONS = 12


def topological_version_ids(tree: VersionTree) -> tuple[str, ...]:
    """Return root-first parent-before-child version ids."""
    children = tree.children_map()
    ordered: list[str] = []

    def visit(version_id: str) -> None:
        ordered.append(version_id)
        for child in children.get(version_id, ()):
            visit(child.version_id)

    visit(tree.root_id)
    return tuple(ordered)


def _reference_bytes(source_id: str, renumber: bool, costs: ByteCostTable) -> int:
    if renumber:
        return costs.price("compact_id")
    return len(source_id.encode("utf-8")) * costs.price("source_id_byte")


def build_plan(
    compiled: "CompiledPublication",
    costs: ByteCostTable,
    modes: dict[str, str],
    renumber: bool,
    merge_adjacent: bool = True,
) -> ExpressionPlan:
    """Build a fully costed plan for one complete mode assignment."""

    tree = compiled.tree
    ordered = topological_version_ids(tree)
    nonroot = ordered[1:]
    children = tree.children_map()

    breakdown: dict[str, int] = {
        "archive_header": costs.price("archive_header"),
        "version_records": len(nonroot) * costs.price("version_record"),
        "stroke_table": 0,
        "id_references": 0,
        "coordinates": 0,
        "blocks": 0,
        "operations": 0,
        "keyframes": 0,
        "keyframe_layers": 0,
        "metadata_text": 0,
    }
    units: list[CoordinateUnit] = []

    # One stroke dictionary for every permitted source stroke.  Revoked ids are
    # never present in ``compiled.allowed_ids``.
    for source_id in compiled.allowed_ids:
        stroke = compiled.replay.strokes[source_id]
        breakdown["stroke_table"] += costs.price("stroke_record")
        breakdown["metadata_text"] += (
            len(stroke.author.encode("utf-8")) + len(stroke.color.encode("utf-8"))
        ) * costs.price("text_byte")
        breakdown["id_references"] += _reference_bytes(source_id, renumber, costs)

    delta_nodes = [vid for vid in nonroot if modes[vid] == MODE_DELTA]
    keyframe_nodes = [vid for vid in nonroot if modes[vid] == MODE_KEYFRAME]

    # Select one merge successor per delta node that has a delta child.  Tree
    # edges give each operation at most one predecessor; selecting at most one
    # successor makes every block a simple branch-local chain.
    successor: dict[str, str] = {}
    if merge_adjacent:
        delta_set = set(delta_nodes)
        for parent_id in delta_nodes:
            delta_children = [
                child.version_id
                for child in children.get(parent_id, ())
                if child.version_id in delta_set
            ]
            if delta_children:
                successor[parent_id] = delta_children[0]

    predecessor = {child_id: parent_id for parent_id, child_id in successor.items()}
    block_starts = [vid for vid in delta_nodes if vid not in predecessor]
    blocks: list[BlockPlan] = []
    for index, start in enumerate(block_starts, start=1):
        chain: list[str] = []
        current: str | None = start
        while current is not None:
            chain.append(current)
            current = successor.get(current)
        blocks.append(BlockPlan(block_id=f"block-{index:02d}", node_ids=tuple(chain)))

    breakdown["blocks"] = len(blocks) * costs.price("block_header")

    for version_id in delta_nodes:
        step = compiled.public_steps[version_id]
        breakdown["operations"] += costs.price("operation_record")

        if isinstance(step, PublicRedactedStep):
            # A redacted edge has no public coordinate or stroke reference.
            continue

        if isinstance(step, PublicBrushStep):
            breakdown["id_references"] += _reference_bytes(step.stroke_id, renumber, costs)
            codec, unit_cost = costs.best_coordinate_codec(step.cells)
            breakdown["coordinates"] += unit_cost
            units.append(
                CoordinateUnit(
                    key=f"delta:{version_id}:brush",
                    location="brush",
                    version_id=version_id,
                    stroke_id=step.stroke_id,
                    cells=step.cells,
                    codec=codec,
                    bytes=unit_cost,
                )
            )
            continue

        if isinstance(step, PublicEraseStep):
            breakdown["metadata_text"] += (
                len(step.author.encode("utf-8")) * costs.price("text_byte")
            )
            for target_index, target in enumerate(step.targets):
                breakdown["id_references"] += _reference_bytes(
                    target.stroke_id, renumber, costs
                )
                codec, unit_cost = costs.best_coordinate_codec(target.cells)
                breakdown["coordinates"] += unit_cost
                units.append(
                    CoordinateUnit(
                        key=f"delta:{version_id}:erase:{target_index}:{target.stroke_id}",
                        location="erase_target",
                        version_id=version_id,
                        stroke_id=target.stroke_id,
                        cells=target.cells,
                        codec=codec,
                        bytes=unit_cost,
                    )
                )
            continue

        raise TypeError(f"unknown public step {type(step)!r}")  # pragma: no cover

    for version_id in keyframe_nodes:
        breakdown["keyframes"] += costs.price("keyframe_header")
        state = compiled.public_states[version_id]
        for source_id in state.active_layers():
            cells = tuple(
                sorted(state.masks[source_id], key=lambda cell: (cell[1], cell[0]))
            )
            breakdown["keyframe_layers"] += costs.price("keyframe_layer")
            breakdown["id_references"] += _reference_bytes(source_id, renumber, costs)
            codec, unit_cost = costs.best_coordinate_codec(cells)
            breakdown["coordinates"] += unit_cost
            units.append(
                CoordinateUnit(
                    key=f"keyframe:{version_id}:layer:{source_id}",
                    location="keyframe_layer",
                    version_id=version_id,
                    stroke_id=source_id,
                    cells=cells,
                    codec=codec,
                    bytes=unit_cost,
                )
            )

    total = sum(breakdown.values())
    return ExpressionPlan(
        modes=dict(modes),
        blocks=tuple(blocks),
        units=tuple(units),
        renumber=renumber,
        total_bytes=total,
        breakdown=breakdown,
    )


def _mode_options(compiled: "CompiledPublication", version_id: str) -> tuple[str, ...]:
    step = compiled.public_steps[version_id]
    if step_is_noop(step):
        # INHERIT is the zero-payload representation.  DELTA remains available
        # because an explicit empty operation can bridge merged block chains.
        return (MODE_INHERIT, MODE_DELTA)
    return (MODE_DELTA, MODE_KEYFRAME)


def optimize_expression(
    compiled: "CompiledPublication",
    costs: ByteCostTable | None = None,
    max_versions: int = MAX_VERSIONS,
) -> OptimizationResult:
    """Find the minimum-cost expression over the bounded version tree."""

    costs = costs or default_cost_table()
    if len(compiled.tree.nodes) > max_versions:
        raise ValueError(
            f"tree has {len(compiled.tree.nodes)} versions; limit is {max_versions}"
        )

    ordered = topological_version_ids(compiled.tree)
    nonroot = ordered[1:]
    option_lists = [_mode_options(compiled, vid) for vid in nonroot]

    best: ExpressionPlan | None = None
    best_rank: tuple[int, int, int, int] | None = None
    candidates_evaluated = 0

    for mode_values in product(*option_lists):
        modes = dict(zip(nonroot, mode_values))
        for renumber in (True, False):
            candidates_evaluated += 1
            candidate = build_plan(compiled, costs, modes, renumber, merge_adjacent=True)
            keyframe_count = sum(mode == MODE_KEYFRAME for mode in modes.values())
            rank = (
                candidate.total_bytes,
                keyframe_count,
                len(candidate.blocks),
                0 if renumber else 1,
            )
            if best is None or best_rank is None or rank < best_rank:
                best = candidate
                best_rank = rank

    assert best is not None
    all_delta_modes = {vid: MODE_DELTA for vid in nonroot}
    baseline = build_plan(
        compiled, costs, all_delta_modes, renumber=True, merge_adjacent=False
    )

    return OptimizationResult(
        plan=best,
        best_bytes=best.total_bytes,
        candidates_evaluated=candidates_evaluated,
        max_versions=max_versions,
        baseline_bytes=baseline.total_bytes,
        cost_table_prices=dict(costs.prices),
    )


def plans_for_cost_sensitivity(
    compiled: "CompiledPublication", costs: ByteCostTable
) -> Iterable[ExpressionPlan]:
    """Yield the all-delta and optimized plans for documentation/debugging."""
    ordered = topological_version_ids(compiled.tree)[1:]
    all_delta = {vid: MODE_DELTA for vid in ordered}
    yield build_plan(compiled, costs, all_delta, renumber=True, merge_adjacent=False)
    yield optimize_expression(compiled, costs).plan
