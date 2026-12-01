"""Canonical replay, eraser hit resolution, and permission projection."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from .model import (
    BrushOperation,
    Cell,
    DotMatrix,
    EraseOperation,
    GridSpec,
    Pixel,
    PublicationPolicy,
    Stroke,
    VersionNode,
    VersionTree,
    matrix_from_pixels,
)


@dataclass(frozen=True)
class CanvasState:
    """Immutable layer state.

    ``masks[stroke_id]`` is the set of grid cells still occupied by that
    stroke.  ``order`` is paint order from bottom to top.  Empty masks are
    retained after a complete erasure so that source history remains explicit.
    """

    grid: GridSpec
    masks: Mapping[str, frozenset[Cell]]
    order: tuple[str, ...]

    def layers_at(self, cell: Cell) -> tuple[str, ...]:
        return tuple(sid for sid in self.order if cell in self.masks.get(sid, frozenset()))

    def top_stroke(self, cell: Cell) -> str | None:
        layers = self.layers_at(cell)
        return layers[-1] if layers else None

    def active_layers(self) -> tuple[str, ...]:
        return tuple(sid for sid in self.order if self.masks.get(sid))

    def with_brush(self, stroke: Stroke) -> "CanvasState":
        masks = dict(self.masks)
        masks[stroke.stroke_id] = frozenset(stroke.cells)
        order = self.order
        if stroke.stroke_id not in order:
            order = order + (stroke.stroke_id,)
        return CanvasState(self.grid, masks, order)

    def with_erasure(self, cells: tuple[Cell, ...] | Sequence[Cell]) -> "CanvasState":
        erase_set = frozenset(cells)
        masks = {
            sid: mask - erase_set
            for sid, mask in self.masks.items()
        }
        return CanvasState(self.grid, masks, self.order)

    def visual(self, strokes: Mapping[str, Stroke]) -> DotMatrix:
        pixels: dict[Cell, Pixel] = {}
        # Bottom-to-top overwrite gives the topmost authored dot at each cell.
        for sid in self.order:
            stroke = strokes.get(sid)
            if stroke is None:
                continue
            for cell in self.masks.get(sid, frozenset()):
                pixels[cell] = Pixel(
                    color=stroke.color,
                    author=stroke.author,
                    stroke_id=sid,
                )
        return matrix_from_pixels(self.grid, pixels)


@dataclass(frozen=True)
class EraseHit:
    """The stroke ids actually intersected by one eraser operation."""

    version_id: str
    operation_id: str
    eraser_cells: tuple[Cell, ...]
    hit_stroke_ids: tuple[str, ...]
    hits_by_cell: tuple[tuple[Cell, tuple[str, ...]], ...]


@dataclass(frozen=True)
class ReplayResult:
    tree: VersionTree
    states: Mapping[str, CanvasState]
    erase_hits: Mapping[str, EraseHit]
    strokes: Mapping[str, Stroke]
    stroke_order: tuple[str, ...]


@dataclass(frozen=True)
class PublicBrushStep:
    version_id: str
    stroke_id: str
    author: str
    color: str
    cells: tuple[Cell, ...]


@dataclass(frozen=True)
class PublicEraseTarget:
    stroke_id: str
    cells: tuple[Cell, ...]


@dataclass(frozen=True)
class PublicEraseStep:
    version_id: str
    operation_id: str
    author: str
    targets: tuple[PublicEraseTarget, ...]


@dataclass(frozen=True)
class PublicRedactedStep:
    version_id: str
    reason: str = "revoked_stroke"


PublicStep = PublicBrushStep | PublicEraseStep | PublicRedactedStep


def step_is_noop(step: PublicStep) -> bool:
    if isinstance(step, PublicRedactedStep):
        return True
    if isinstance(step, PublicEraseStep):
        return not step.targets
    return False


@dataclass(frozen=True)
class CompiledPublication:
    """The permission-filtered semantic replay used by the exporter."""

    tree: VersionTree
    policy: PublicationPolicy
    replay: ReplayResult
    allowed_ids: tuple[str, ...]
    export_id_map: Mapping[str, int]
    public_states: Mapping[str, CanvasState]
    public_steps: Mapping[str, PublicStep]
    matrices: Mapping[str, DotMatrix]

    def export_id(self, source_stroke_id: str) -> int:
        return self.export_id_map[source_stroke_id]

    def branch_matrices(self, path: tuple[str, ...]) -> tuple[DotMatrix, ...]:
        return tuple(self.matrices[version_id] for version_id in path)


def replay_tree(tree: VersionTree) -> ReplayResult:
    """Replay every tree edge from its parent state.

    Eraser targets are resolved by geometric occupancy at the moment of the
    erase, never by trusting an externally supplied target list.
    """

    by_id = tree.node_map()
    children = tree.children_map()
    root_state = CanvasState(tree.grid, {}, ())
    states: dict[str, CanvasState] = {tree.root_id: root_state}
    erase_hits: dict[str, EraseHit] = {}
    strokes: dict[str, Stroke] = {}
    stroke_order: list[str] = []

    def visit(version_id: str) -> None:
        for child in children.get(version_id, ()):
            parent_state = states[version_id]
            operation = child.operation
            assert operation is not None

            if isinstance(operation, BrushOperation):
                stroke = operation.stroke
                if stroke.stroke_id in strokes:
                    raise ValueError(
                        f"duplicate source stroke id {stroke.stroke_id!r} in version tree"
                    )
                strokes[stroke.stroke_id] = stroke
                stroke_order.append(stroke.stroke_id)
                states[child.version_id] = parent_state.with_brush(stroke)

            elif isinstance(operation, EraseOperation):
                hit_ids: list[str] = []
                seen: set[str] = set()
                hits_by_cell: list[tuple[Cell, tuple[str, ...]]] = []
                for cell in operation.cells:
                    layers = parent_state.layers_at(cell)
                    hits_by_cell.append((cell, layers))
                    for sid in layers:
                        if sid not in seen:
                            seen.add(sid)
                            hit_ids.append(sid)
                erase_hits[child.version_id] = EraseHit(
                    version_id=child.version_id,
                    operation_id=operation.operation_id,
                    eraser_cells=operation.cells,
                    hit_stroke_ids=tuple(hit_ids),
                    hits_by_cell=tuple(hits_by_cell),
                )
                states[child.version_id] = parent_state.with_erasure(operation.cells)
            else:  # pragma: no cover - exhaustive union
                raise TypeError(f"unsupported operation {type(operation)!r}")

            visit(child.version_id)

    visit(tree.root_id)

    if len(states) != len(tree.nodes):
        raise RuntimeError("version tree replay did not visit every node")

    return ReplayResult(
        tree=tree,
        states=states,
        erase_hits=erase_hits,
        strokes=strokes,
        stroke_order=tuple(stroke_order),
    )


def _filtered_state(state: CanvasState, allowed: frozenset[str]) -> CanvasState:
    masks = {sid: state.masks[sid] for sid in state.order if sid in allowed}
    order = tuple(sid for sid in state.order if sid in allowed)
    return CanvasState(state.grid, masks, order)


def compile_publication(
    tree: VersionTree, policy: PublicationPolicy | None = None
) -> CompiledPublication:
    """Replay the full source tree and project it through ``policy``."""

    policy = policy or PublicationPolicy()
    replay = replay_tree(tree)
    allowed_ids = tuple(sid for sid in replay.stroke_order if policy.is_allowed(sid))
    allowed_set = frozenset(allowed_ids)
    export_id_map = {sid: index + 1 for index, sid in enumerate(allowed_ids)}

    public_states = {
        version_id: _filtered_state(state, allowed_set)
        for version_id, state in replay.states.items()
    }

    public_steps: dict[str, PublicStep] = {}
    by_id = tree.node_map()
    for node in tree.nodes:
        if node.version_id == tree.root_id:
            continue
        operation = node.operation
        assert operation is not None
        parent_public = public_states[node.parent_id]  # type: ignore[index]
        child_public = public_states[node.version_id]

        if isinstance(operation, BrushOperation):
            stroke = operation.stroke
            if policy.is_allowed(stroke.stroke_id):
                public_steps[node.version_id] = PublicBrushStep(
                    version_id=node.version_id,
                    stroke_id=stroke.stroke_id,
                    author=stroke.author,
                    color=stroke.color,
                    cells=stroke.cells,
                )
            else:
                public_steps[node.version_id] = PublicRedactedStep(
                    version_id=node.version_id
                )
        else:
            targets: list[PublicEraseTarget] = []
            for sid in parent_public.order:
                before = parent_public.masks.get(sid, frozenset())
                after = child_public.masks.get(sid, frozenset())
                removed = tuple(sorted(before - after, key=lambda cell: (cell[1], cell[0])))
                if removed:
                    targets.append(PublicEraseTarget(stroke_id=sid, cells=removed))
            public_steps[node.version_id] = PublicEraseStep(
                version_id=node.version_id,
                operation_id=operation.operation_id,
                author=operation.author,
                targets=tuple(targets),
            )

    matrices = {
        version_id: state.visual(
            {sid: replay.strokes[sid] for sid in state.order if sid in replay.strokes}
        )
        for version_id, state in public_states.items()
    }

    return CompiledPublication(
        tree=tree,
        policy=policy,
        replay=replay,
        allowed_ids=allowed_ids,
        export_id_map=export_id_map,
        public_states=public_states,
        public_steps=public_steps,
        matrices=matrices,
    )


def apply_public_step(state: CanvasState, step: PublicStep) -> CanvasState:
    """Apply one compiled public transition to a decoded state."""

    if isinstance(step, PublicRedactedStep):
        return state
    if isinstance(step, PublicBrushStep):
        masks = dict(state.masks)
        masks[step.stroke_id] = frozenset(step.cells)
        order = state.order
        if step.stroke_id not in order:
            order = order + (step.stroke_id,)
        return CanvasState(state.grid, masks, order)
    if isinstance(step, PublicEraseStep):
        masks = dict(state.masks)
        for target in step.targets:
            current = masks.get(target.stroke_id, frozenset())
            masks[target.stroke_id] = current - frozenset(target.cells)
        return CanvasState(state.grid, masks, state.order)
    raise TypeError(f"unknown public step {type(step)!r}")  # pragma: no cover
