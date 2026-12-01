"""JSON-safe export archive, decoder, and branch-by-branch verification."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .codec import decode_coordinates, encode_coordinates
from .model import Cell, DotMatrix, GridSpec, Pixel
from .optimizer import topological_version_ids
from .plan import MODE_KEYFRAME, MODE_ROOT, ExpressionPlan
from .replay import (
    CanvasState,
    CompiledPublication,
    PublicBrushStep,
    PublicEraseStep,
    PublicRedactedStep,
    apply_public_step,
)

FORMAT_ID = "whiteboard-replay-export/1"


@dataclass(frozen=True)
class DecodedArchive:
    archive: dict[str, Any]
    grid: GridSpec
    stroke_meta: Mapping[str, tuple[str, str]]
    steps: Mapping[str, Any]
    keyframe_states: Mapping[str, CanvasState]
    states: Mapping[str, CanvasState]
    matrices: Mapping[str, DotMatrix]


@dataclass(frozen=True)
class BranchCheck:
    path: tuple[str, ...]
    stops: int
    ok: bool
    failures: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class VerificationReport:
    ok: bool
    paths_checked: int
    stops_checked: int
    checks: tuple[BranchCheck, ...]
    failures: tuple[str, ...] = field(default_factory=tuple)
    privacy_ok: bool = True
    privacy_failures: tuple[str, ...] = field(default_factory=tuple)


def _reference(source_id: str, plan: ExpressionPlan, compiled: CompiledPublication) -> Any:
    return compiled.export_id_map[source_id] if plan.renumber else source_id


def build_archive(
    plan: ExpressionPlan,
    compiled: CompiledPublication,
    cost_prices: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Render the selected plan into a JSON-safe export archive."""

    tree = compiled.tree
    by_id = tree.node_map()
    ordered = topological_version_ids(tree)
    unit_by_key = {unit.key: unit for unit in plan.units}

    stroke_entries: list[dict[str, Any]] = []
    for source_id in compiled.allowed_ids:
        stroke = compiled.replay.strokes[source_id]
        stroke_entries.append(
            {
                "id": _reference(source_id, plan, compiled),
                "author": stroke.author,
                "color": stroke.color,
            }
        )

    block_by_node: dict[str, str] = {}
    for block in plan.blocks:
        for version_id in block.node_ids:
            block_by_node[version_id] = block.block_id

    node_entries: list[dict[str, Any]] = []
    for version_id in ordered:
        node = by_id[version_id]
        if version_id == tree.root_id:
            mode = MODE_ROOT
        else:
            mode = plan.modes[version_id]
        node_entries.append(
            {
                "id": version_id,
                "parent": node.parent_id,
                "mode": mode,
                "block": block_by_node.get(version_id),
            }
        )

    block_entries = [
        {"id": block.block_id, "node_ids": list(block.node_ids)} for block in plan.blocks
    ]

    operation_entries: list[dict[str, Any]] = []
    for version_id in ordered[1:]:
        if plan.modes[version_id] != "delta":
            continue
        step = compiled.public_steps[version_id]
        node = by_id[version_id]
        assert node.operation is not None

        if isinstance(step, PublicRedactedStep):
            operation_entries.append({"node": version_id, "type": "redacted"})
            continue

        if isinstance(step, PublicBrushStep):
            unit_key = f"delta:{version_id}:brush"
            unit = unit_by_key[unit_key]
            operation_entries.append(
                {
                    "node": version_id,
                    "type": "brush",
                    "operation_id": node.operation.operation_id,
                    "stroke": _reference(step.stroke_id, plan, compiled),
                    "encoding": encode_coordinates(unit.cells, unit.codec),
                }
            )
            continue

        if isinstance(step, PublicEraseStep):
            targets: list[dict[str, Any]] = []
            for target_index, target in enumerate(step.targets):
                unit_key = f"delta:{version_id}:erase:{target_index}:{target.stroke_id}"
                unit = unit_by_key[unit_key]
                targets.append(
                    {
                        "stroke": _reference(target.stroke_id, plan, compiled),
                        "encoding": encode_coordinates(unit.cells, unit.codec),
                    }
                )
            operation_entries.append(
                {
                    "node": version_id,
                    "type": "erase",
                    "operation_id": step.operation_id,
                    "author": step.author,
                    "targets": targets,
                }
            )
            continue

        raise TypeError(f"cannot render step {type(step)!r}")  # pragma: no cover

    keyframe_entries: list[dict[str, Any]] = []
    for version_id in ordered[1:]:
        if plan.modes[version_id] != MODE_KEYFRAME:
            continue
        state = compiled.public_states[version_id]
        layers: list[dict[str, Any]] = []
        for source_id in state.active_layers():
            unit_key = f"keyframe:{version_id}:layer:{source_id}"
            unit = unit_by_key[unit_key]
            layers.append(
                {
                    "stroke": _reference(source_id, plan, compiled),
                    "encoding": encode_coordinates(unit.cells, unit.codec),
                }
            )
        keyframe_entries.append({"node": version_id, "layers": layers})

    archive: dict[str, Any] = {
        "format": FORMAT_ID,
        "grid": {"width": tree.grid.width, "height": tree.grid.height},
        "id_scheme": "compact" if plan.renumber else "source",
        "version_limit": 12,
        "strokes": stroke_entries,
        "nodes": node_entries,
        "blocks": block_entries,
        "operations": operation_entries,
        "keyframes": keyframe_entries,
        "optimization": {
            "minimum_bytes": plan.total_bytes,
            "breakdown": dict(plan.breakdown),
        },
    }
    if cost_prices is not None:
        archive["cost_prices"] = dict(cost_prices)
    return archive


def archive_to_json(archive: Mapping[str, Any]) -> str:
    return json.dumps(archive, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def archive_from_json(text: str) -> dict[str, Any]:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("archive JSON must be an object")
    return data


def write_archive(path: str | Path, archive: Mapping[str, Any]) -> Path:
    path = Path(path)
    path.write_text(archive_to_json(archive), encoding="utf-8")
    return path


def _visual_from_metadata(
    state: CanvasState, meta: Mapping[str, tuple[str, str]]
) -> DotMatrix:
    pixels: dict[Cell, Pixel] = {}
    for stroke_ref in state.order:
        author_color = meta.get(stroke_ref)
        if author_color is None:
            raise ValueError(f"archive references unknown stroke {stroke_ref!r}")
        author, color = author_color
        for cell in state.masks.get(stroke_ref, frozenset()):
            pixels[cell] = Pixel(color=color, author=author, stroke_id=stroke_ref)
    return DotMatrix(grid=state.grid, pixels=pixels)


def decode_archive(archive: Mapping[str, Any]) -> DecodedArchive:
    """Decode an archive and synthesize every version state along its tree."""

    if archive.get("format") != FORMAT_ID:
        raise ValueError(f"unsupported archive format {archive.get('format')!r}")
    grid_data = archive["grid"]
    grid = GridSpec(int(grid_data["width"]), int(grid_data["height"]))

    stroke_meta: dict[str, tuple[str, str]] = {}
    for entry in archive.get("strokes", []):
        stroke_ref = str(entry["id"])
        stroke_meta[stroke_ref] = (str(entry["author"]), str(entry["color"]))

    steps: dict[str, Any] = {}
    for operation in archive.get("operations", []):
        version_id = str(operation["node"])
        kind = operation["type"]
        if kind == "redacted":
            steps[version_id] = PublicRedactedStep(version_id=version_id)
        elif kind == "brush":
            cells = decode_coordinates(operation["encoding"], grid)
            stroke_ref = str(operation["stroke"])
            author, color = stroke_meta[stroke_ref]
            steps[version_id] = PublicBrushStep(
                version_id=version_id,
                stroke_id=stroke_ref,
                author=author,
                color=color,
                cells=cells,
            )
        elif kind == "erase":
            from .replay import PublicEraseTarget

            targets = [
                PublicEraseTarget(
                    stroke_id=str(target["stroke"]),
                    cells=decode_coordinates(target["encoding"], grid),
                )
                for target in operation.get("targets", [])
            ]
            steps[version_id] = PublicEraseStep(
                version_id=version_id,
                operation_id=str(operation.get("operation_id", version_id)),
                author=str(operation.get("author", "")),
                targets=tuple(targets),
            )
        else:
            raise ValueError(f"unknown operation type {kind!r}")

    keyframe_states: dict[str, CanvasState] = {}
    for keyframe in archive.get("keyframes", []):
        version_id = str(keyframe["node"])
        masks: dict[str, frozenset[Cell]] = {}
        order: list[str] = []
        for layer in keyframe.get("layers", []):
            stroke_ref = str(layer["stroke"])
            cells = decode_coordinates(layer["encoding"], grid)
            masks[stroke_ref] = frozenset(cells)
            order.append(stroke_ref)
        keyframe_states[version_id] = CanvasState(grid, masks, tuple(order))

    nodes = list(archive.get("nodes", []))
    by_id: dict[str, dict[str, Any]] = {str(node["id"]): node for node in nodes}
    root_id = next(str(node["id"]) for node in nodes if node.get("parent") is None)
    states: dict[str, CanvasState] = {}
    matrices: dict[str, DotMatrix] = {}

    def decode_node(version_id: str) -> CanvasState:
        node = by_id[version_id]
        if version_id == root_id:
            state = CanvasState(grid, {}, ())
        else:
            parent_id = str(node["parent"])
            parent_state = decode_node(parent_id)
            mode = node.get("mode")
            if mode == "keyframe":
                state = keyframe_states[version_id]
            elif mode == "inherit":
                state = parent_state
            elif mode == "delta":
                state = apply_public_step(parent_state, steps[version_id])
            else:
                raise ValueError(f"unknown node mode {mode!r} at {version_id!r}")
        states[version_id] = state
        matrices[version_id] = _visual_from_metadata(state, stroke_meta)
        return state

    # Decode every node.  Parent recursion also works for JSON archives whose
    # node order is not topologically sorted.
    for node in nodes:
        decode_node(str(node["id"]))

    return DecodedArchive(
        archive=dict(archive),
        grid=grid,
        stroke_meta=stroke_meta,
        steps=steps,
        keyframe_states=keyframe_states,
        states=states,
        matrices=matrices,
    )


def _privacy_check(
    archive: Mapping[str, Any], compiled: CompiledPublication
) -> tuple[bool, tuple[str, ...]]:
    failures: list[str] = []
    text = archive_to_json(archive)
    for revoked_id in compiled.policy.revoked_stroke_ids:
        if revoked_id in text:
            failures.append(f"revoked stroke id {revoked_id!r} appears in archive text")

    allowed_cells: set[Cell] = set()
    for source_id in compiled.allowed_ids:
        allowed_cells.update(compiled.replay.strokes[source_id].cells)

    encoded_cells: set[Cell] = set()
    for operation in archive.get("operations", []):
        if operation.get("type") == "brush":
            encoded_cells.update(decode_coordinates(operation["encoding"]))
        elif operation.get("type") == "erase":
            for target in operation.get("targets", []):
                encoded_cells.update(decode_coordinates(target["encoding"]))
    for keyframe in archive.get("keyframes", []):
        for layer in keyframe.get("layers", []):
            encoded_cells.update(decode_coordinates(layer["encoding"]))

    outside = sorted(encoded_cells - allowed_cells)
    if outside:
        failures.append(f"archive contains coordinates outside permitted strokes: {outside[:10]}")
    return not failures, tuple(failures)


def verify_archive(
    archive: Mapping[str, Any],
    compiled: CompiledPublication,
    decoded: DecodedArchive | None = None,
) -> VerificationReport:
    """Decode every published branch and compare all stops with the projection."""

    decoded = decoded or decode_archive(archive)
    if archive.get("id_scheme") == "compact":
        id_map = {str(export_id): source_id for source_id, export_id in compiled.export_id_map.items()}
    else:
        id_map = {source_id: source_id for source_id in compiled.allowed_ids}

    checks: list[BranchCheck] = []
    all_failures: list[str] = []
    stops_checked = 0

    for path in compiled.tree.all_paths():
        failures: list[str] = []
        for version_id in path:
            stops_checked += 1
            expected_state = compiled.public_states[version_id]
            actual_state = decoded.states[version_id]

            expected_masks = {
                source_id: set(cells)
                for source_id, cells in expected_state.masks.items()
                if cells
            }
            actual_masks = {
                id_map.get(stroke_ref, stroke_ref): set(cells)
                for stroke_ref, cells in actual_state.masks.items()
                if cells
            }
            if actual_masks != expected_masks:
                failures.append(f"{version_id}: decoded layer masks do not match permitted replay")

            expected_visual = compiled.matrices[version_id].visual_key()
            actual_visual = decoded.matrices[version_id].visual_key()
            if actual_visual != expected_visual:
                failures.append(f"{version_id}: decoded dot matrix does not match permitted synthesis")

            expected_pixels = compiled.matrices[version_id].pixels
            actual_pixels = decoded.matrices[version_id].pixels
            for cell, expected_pixel in expected_pixels.items():
                actual_pixel = actual_pixels.get(cell)
                if actual_pixel is None:
                    failures.append(f"{version_id}: missing dot at {cell}")
                elif (
                    actual_pixel.color != expected_pixel.color
                    or actual_pixel.author != expected_pixel.author
                ):
                    failures.append(
                        f"{version_id}: pixel at {cell} has {actual_pixel.color}/"
                        f"{actual_pixel.author}, expected {expected_pixel.color}/"
                        f"{expected_pixel.author}"
                    )
        check = BranchCheck(path=path, stops=len(path), ok=not failures, failures=tuple(failures))
        checks.append(check)
        if failures:
            all_failures.extend(f"{path[-1]}: {item}" for item in failures)

    privacy_ok, privacy_failures = _privacy_check(archive, compiled)
    if not privacy_ok:
        all_failures.extend(privacy_failures)

    return VerificationReport(
        ok=not all_failures,
        paths_checked=len(checks),
        stops_checked=stops_checked,
        checks=tuple(checks),
        failures=tuple(all_failures),
        privacy_ok=privacy_ok,
        privacy_failures=privacy_failures,
    )
