"""Loading and validation of acceptance datasets.

The dataset describes a set of nested rectangle layers and, for every page,
how those layers are placed, which region is visible, which fields were
approved for external release and which covers were proposed.

The JSON shape is::

    {
      "schema": "redact-acceptance/1",
      "name": "optional dataset name",
      "layers": [
        {"id": "root", "parent": null, "transform": [1,0,0,1,0,0]},
        {"id": "child", "parent": "root", "transform": [0,1,-1,0,40,0]}
      ],
      "fields": [
        {"id": "f1", "label": "account",
         "value": "1234", "layer": "child", "rect": [2, 2, 6, 3]}
      ],
      "covers": [
        {"id": "c1", "layer": "root", "rect": [0, 0, 4, 4],
         "opaque": true, "visible_on": "all"}
      ],
      "pages": [
        {"id": "p1",
         "clip": [0, 0, 40, 20],
         "bleed": [-2, -2, 44, 24],
         "header": [0, 0, 40, 4],
         "view": [1, 0, 0, 1, 0, 0],
         "layers": ["root", "child"],
         "placements": {"root": [1, 0, 0, 1, 0, 0]},
         "projections": {"print": [1, 0, 0, 1, 2, 2]},
         "approved": ["f1"],
         "proposed": ["c1"],
         "text_items": [
           {"id": "t1", "layer": "child", "rect": [2, 2, 6, 3],
            "text": "1234", "source": "f1", "order": 0}
         ],
         "notices": [
           {"id": "n1", "layer": "root", "rect": [0, 16, 30, 4],
            "text": "f1 was covered", "field": "f1", "claims": "covered"}
         ]}
      ]
    }

All coordinates and matrix entries must stay on the integer grid; the loader
rejects anything else so downstream arithmetic is exact.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .geometry import Affine, GeometryError, Rect, is_integral

__all__ = [
    "PROJECTIONS",
    "PREVIEW",
    "PRINT",
    "TEXT",
    "SchemaError",
    "Layer",
    "Field",
    "Cover",
    "TextItem",
    "Notice",
    "Page",
    "Scene",
    "load_dataset",
    "load_json_file",
]

PREVIEW = "preview"
PRINT = "print"
TEXT = "text"
PROJECTIONS: tuple[str, str, str] = (PREVIEW, PRINT, TEXT)

SUPPORTED_SCHEMA = "redact-acceptance/1"


class SchemaError(ValueError):
    """Raised when a dataset does not satisfy the documented schema."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


# --------------------------------------------------------------------------
# primitive readers
# --------------------------------------------------------------------------


def _fail(path: str, message: str) -> SchemaError:
    return SchemaError(path, message)


def _expect_mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _fail(path, f"expected an object, got {type(value).__name__}")
    return value


def _expect_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, (list, tuple)):
        raise _fail(path, f"expected a list, got {type(value).__name__}")
    return list(value)


def _expect_str(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value:
        raise _fail(path, f"expected a non-empty string, got {value!r}")
    return value


def _expect_bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise _fail(path, f"expected true/false, got {value!r}")
    return value


def _require(obj: Mapping[str, Any], key: str, path: str) -> Any:
    if key not in obj:
        raise _fail(path, f"missing required key {key!r}")
    return obj[key]


def _optional(obj: Mapping[str, Any], key: str, default: Any) -> Any:
    return obj.get(key, default)


def _grid_rect(value: Any, path: str) -> Rect:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise _fail(path, f"expected [x, y, w, h], got {value!r}")
    try:
        rect = Rect.from_sequence(value, where=path)
    except GeometryError as exc:
        raise _fail(path, str(exc)) from exc
    if not all(is_integral(v) for v in rect.as_list()):
        raise _fail(path, f"coordinates must lie on the integer grid, got {value!r}")
    return rect


def _grid_matrix(value: Any, path: str) -> Affine:
    if not isinstance(value, (list, tuple)) or len(value) != 6:
        raise _fail(path, f"expected [a, b, c, d, e, f], got {value!r}")
    try:
        matrix = Affine.from_sequence(value, where=path)
    except GeometryError as exc:
        raise _fail(path, str(exc)) from exc
    if not matrix.is_integral():
        raise _fail(path, f"matrix entries must lie on the integer grid, got {value!r}")
    if matrix.determinant == 0:
        raise _fail(path, f"matrix is singular and cannot be inverted: {value!r}")
    _check_orthogonal(matrix, path, value)
    return matrix


def _check_orthogonal(matrix: Affine, path: str, raw: Any) -> None:
    """Rotations, reflections and translations only: no shear, no scaling.

    The task is about rotation and translation on an integer grid, so the
    linear part must be orthogonal with unit-length axes.  A shear or an
    arbitrary scale changes the layer's size and is rejected rather than
    silently accepted.
    """
    ax2 = matrix.a * matrix.a + matrix.b * matrix.b
    cx2 = matrix.c * matrix.c + matrix.d * matrix.d
    dot = matrix.a * matrix.c + matrix.b * matrix.d
    if dot != 0 or ax2 != cx2 or ax2 != 1:
        raise _fail(
            path,
            f"expected a rotation/reflection/translation (unit orthogonal matrix), got {raw!r}",
        )


def _unique_ids(entries: Iterable[tuple[str, str]], kind: str) -> None:
    seen: dict[str, str] = {}
    for identifier, path in entries:
        if identifier in seen:
            raise _fail(path, f"duplicate {kind} id {identifier!r} (first at {seen[identifier]})")
        seen[identifier] = path


def _index(entries: Iterable[Any], attr: str = "id") -> dict[str, Any]:
    return {getattr(e, attr): e for e in entries}


# --------------------------------------------------------------------------
# dataclasses
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Layer:
    id: str
    parent: str | None
    transform: Affine


@dataclass(frozen=True)
class Field:
    id: str
    label: str
    value: str
    layer: str
    rect: Rect


@dataclass(frozen=True)
class Cover:
    id: str
    layer: str
    rect: Rect
    opaque: bool
    visible_on: tuple[str, ...]

    def applies_to(self, projection: str) -> bool:
        return projection in self.visible_on


@dataclass(frozen=True)
class TextItem:
    id: str
    layer: str
    rect: Rect
    text: str
    source: str | None
    order: int


@dataclass(frozen=True)
class Notice:
    id: str
    layer: str
    rect: Rect
    text: str
    field: str
    claims: str


@dataclass(frozen=True)
class Page:
    id: str
    clip: Rect
    bleed: Rect | None
    header: Rect | None
    view: Affine
    layers: tuple[str, ...]
    placements: Mapping[str, Affine]
    projections: Mapping[str, Affine]
    approved: tuple[str, ...]
    proposed: tuple[str, ...]
    text_items: tuple[TextItem, ...]
    notices: tuple[Notice, ...]

    def region(self, projection: str) -> tuple[Rect, str]:
        """Visible region for a projection and a human readable origin."""
        if projection == PRINT and self.bleed is not None:
            return self.bleed, "bleed"
        return self.clip, "clip"

    def projection_matrix(self, projection: str) -> Affine:
        return self.projections.get(projection, Affine.identity())

    def active_layers(self) -> tuple[str, ...]:
        """Layers placed on this page, in declared order."""
        return self.layers


@dataclass(frozen=True)
class Scene:
    name: str
    layers: Mapping[str, Layer]
    fields: Mapping[str, Field]
    covers: Mapping[str, Cover]
    pages: tuple[Page, ...]

    # -- layer graph ---------------------------------------------------
    def layer_chain(self, layer_id: str, *, where: str = "layer") -> list[str]:
        """Return ``[leaf, ..., root]`` for ``layer_id``."""
        if layer_id not in self.layers:
            raise _fail(where, f"unknown layer {layer_id!r}")
        chain: list[str] = []
        seen: set[str] = set()
        current: str | None = layer_id
        while current is not None:
            if current in seen:
                raise _fail(where, f"layer parent cycle at {current!r}")
            seen.add(current)
            chain.append(current)
            current = self.layers[current].parent
            if current is not None and current not in self.layers:
                raise _fail(where, f"unknown parent layer {current!r}")
        return chain


# --------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------


def load_dataset(data: Any) -> Scene:
    root = _expect_mapping(data, "$")
    schema = _require(root, "schema", "$")
    if schema != SUPPORTED_SCHEMA:
        raise _fail("$.schema", f"unsupported schema {schema!r}, expected {SUPPORTED_SCHEMA!r}")

    name = root.get("name", "dataset")
    if not isinstance(name, str):
        raise _fail("$.name", f"expected a string, got {name!r}")

    # layers -----------------------------------------------------------
    raw_layers = _expect_list(_require(root, "layers", "$"), "$.layers")
    layers: list[Layer] = []
    for i, raw in enumerate(raw_layers):
        path = f"$.layers[{i}]"
        obj = _expect_mapping(raw, path)
        layer_id = _expect_str(_require(obj, "id", path), f"{path}.id")
        parent = _optional(obj, "parent", None)
        if parent is not None:
            parent = _expect_str(parent, f"{path}.parent")
        transform_raw = _optional(obj, "transform", [1, 0, 0, 1, 0, 0])
        transform = _grid_matrix(transform_raw, f"{path}.transform")
        layers.append(Layer(layer_id, parent, transform))
    _unique_ids(((l.id, f"$.layers[{i}]") for i, l in enumerate(layers)), "layer")
    layer_map = _index(layers)
    for i, layer in enumerate(layers):
        if layer.parent is not None and layer.parent not in layer_map:
            raise _fail(f"$.layers[{i}].parent", f"unknown layer {layer.parent!r}")

    # fields -----------------------------------------------------------
    raw_fields = _expect_list(_require(root, "fields", "$"), "$.fields")
    fields: list[Field] = []
    for i, raw in enumerate(raw_fields):
        path = f"$.fields[{i}]"
        obj = _expect_mapping(raw, path)
        field_id = _expect_str(_require(obj, "id", path), f"{path}.id")
        label = _expect_str(_require(obj, "label", path), f"{path}.label")
        value = _expect_str(_require(obj, "value", path), f"{path}.value")
        layer = _expect_str(_require(obj, "layer", path), f"{path}.layer")
        rect = _grid_rect(_require(obj, "rect", path), f"{path}.rect")
        if layer not in layer_map:
            raise _fail(f"{path}.layer", f"unknown layer {layer!r}")
        fields.append(Field(field_id, label, value, layer, rect))
    _unique_ids(((f.id, f"$.fields[{i}]") for i, f in enumerate(fields)), "field")
    field_map = _index(fields)

    # covers -----------------------------------------------------------
    raw_covers = _expect_list(_require(root, "covers", "$"), "$.covers")
    covers: list[Cover] = []
    for i, raw in enumerate(raw_covers):
        path = f"$.covers[{i}]"
        obj = _expect_mapping(raw, path)
        cover_id = _expect_str(_require(obj, "id", path), f"{path}.id")
        layer = _expect_str(_require(obj, "layer", path), f"{path}.layer")
        rect = _grid_rect(_require(obj, "rect", path), f"{path}.rect")
        if layer not in layer_map:
            raise _fail(f"{path}.layer", f"unknown layer {layer!r}")
        opaque = _expect_bool(_optional(obj, "opaque", True), f"{path}.opaque")
        visible_on_raw = _optional(obj, "visible_on", "all")
        visible_on = _parse_projections(visible_on_raw, f"{path}.visible_on")
        covers.append(Cover(cover_id, layer, rect, opaque, visible_on))
    _unique_ids(((c.id, f"$.covers[{i}]") for i, c in enumerate(covers)), "cover")
    cover_map = _index(covers)

    # pages ------------------------------------------------------------
    raw_pages = _expect_list(_require(root, "pages", "$"), "$.pages")
    if not raw_pages:
        raise _fail("$.pages", "at least one page is required")
    pages: list[Page] = []
    for i, raw in enumerate(raw_pages):
        pages.append(
            _load_page(
                raw,
                f"$.pages[{i}]",
                layer_map=layer_map,
                field_map=field_map,
                cover_map=cover_map,
            )
        )
    _unique_ids(((p.id, f"$.pages[{i}]") for i, p in enumerate(pages)), "page")

    return Scene(
        name=name,
        layers=layer_map,
        fields=field_map,
        covers=cover_map,
        pages=tuple(pages),
    )


def _parse_projections(value: Any, path: str) -> tuple[str, ...]:
    if value == "all":
        return PROJECTIONS
    items = _expect_list(value, path)
    parsed: list[str] = []
    for j, item in enumerate(items):
        name = _expect_str(item, f"{path}[{j}]")
        if name not in PROJECTIONS:
            raise _fail(f"{path}[{j}]", f"unknown projection {name!r}; expected one of {PROJECTIONS}")
        if name not in parsed:
            parsed.append(name)
    if not parsed:
        raise _fail(path, "at least one projection is required (or use \"all\")")
    return tuple(parsed)


def _load_page(
    raw: Any,
    path: str,
    *,
    layer_map: Mapping[str, Layer],
    field_map: Mapping[str, Field],
    cover_map: Mapping[str, Cover],
) -> Page:
    obj = _expect_mapping(raw, path)
    page_id = _expect_str(_require(obj, "id", path), f"{path}.id")
    clip = _grid_rect(_require(obj, "clip", path), f"{path}.clip")
    bleed_raw = _optional(obj, "bleed", None)
    bleed = None if bleed_raw is None else _grid_rect(bleed_raw, f"{path}.bleed")
    header_raw = _optional(obj, "header", None)
    header = None if header_raw is None else _grid_rect(header_raw, f"{path}.header")
    view = _grid_matrix(_optional(obj, "view", [1, 0, 0, 1, 0, 0]), f"{path}.view")

    layers_raw = _optional(obj, "layers", None)
    if layers_raw is None:
        # Default: every declared layer participates on every page.
        active_layers: tuple[str, ...] = tuple(layer_map.keys())
    else:
        active: list[str] = []
        for j, layer_id in enumerate(_expect_list(layers_raw, f"{path}.layers")):
            name = _expect_str(layer_id, f"{path}.layers[{j}]")
            if name not in layer_map:
                raise _fail(f"{path}.layers[{j}]", f"unknown layer {name!r}")
            if name in active:
                raise _fail(f"{path}.layers[{j}]", f"duplicate layer {name!r}")
            active.append(name)
        active_layers = tuple(active)

    placements_raw = _expect_mapping(_optional(obj, "placements", {}), f"{path}.placements")
    placements: dict[str, Affine] = {}
    for layer_id, matrix_raw in placements_raw.items():
        if layer_id not in layer_map:
            raise _fail(f"{path}.placements", f"unknown layer {layer_id!r}")
        placements[layer_id] = _grid_matrix(matrix_raw, f"{path}.placements.{layer_id}")

    projections_raw = _expect_mapping(_optional(obj, "projections", {}), f"{path}.projections")
    projections: dict[str, Affine] = {}
    for proj_name, matrix_raw in projections_raw.items():
        if proj_name not in PROJECTIONS:
            raise _fail(f"{path}.projections", f"unknown projection {proj_name!r}")
        projections[proj_name] = _grid_matrix(matrix_raw, f"{path}.projections.{proj_name}")

    approved = _parse_id_list(_optional(obj, "approved", []), f"{path}.approved", field_map, "field")
    proposed = _parse_id_list(_optional(obj, "proposed", []), f"{path}.proposed", cover_map, "cover")

    text_items: list[TextItem] = []
    raw_text = _expect_list(_optional(obj, "text_items", []), f"{path}.text_items")
    for j, raw_item in enumerate(raw_text):
        ipath = f"{path}.text_items[{j}]"
        iobj = _expect_mapping(raw_item, ipath)
        item_id = _expect_str(_require(iobj, "id", ipath), f"{ipath}.id")
        layer = _expect_str(_require(iobj, "layer", ipath), f"{ipath}.layer")
        if layer not in layer_map:
            raise _fail(f"{ipath}.layer", f"unknown layer {layer!r}")
        rect = _grid_rect(_require(iobj, "rect", ipath), f"{ipath}.rect")
        text = _expect_str(_require(iobj, "text", ipath), f"{ipath}.text")
        source = _optional(iobj, "source", None)
        if source is not None:
            source = _expect_str(source, f"{ipath}.source")
            if source not in field_map:
                raise _fail(f"{ipath}.source", f"unknown field {source!r}")
        order_raw = _optional(iobj, "order", j)
        if isinstance(order_raw, bool) or not isinstance(order_raw, int):
            raise _fail(f"{ipath}.order", f"expected an integer, got {order_raw!r}")
        text_items.append(TextItem(item_id, layer, rect, text, source, order_raw))
    _unique_ids(((t.id, f"{path}.text_items[{j}]") for j, t in enumerate(text_items)), "text item")
    orders = [t.order for t in text_items]
    if len(set(orders)) != len(orders):
        raise _fail(f"{path}.text_items", "text item order values must be unique")

    notices: list[Notice] = []
    raw_notices = _expect_list(_optional(obj, "notices", []), f"{path}.notices")
    for j, raw_notice in enumerate(raw_notices):
        npath = f"{path}.notices[{j}]"
        nobj = _expect_mapping(raw_notice, npath)
        notice_id = _expect_str(_require(nobj, "id", npath), f"{npath}.id")
        layer = _expect_str(_require(nobj, "layer", npath), f"{npath}.layer")
        if layer not in layer_map:
            raise _fail(f"{npath}.layer", f"unknown layer {layer!r}")
        rect = _grid_rect(_require(nobj, "rect", npath), f"{npath}.rect")
        text = _expect_str(_require(nobj, "text", npath), f"{npath}.text")
        field_id = _expect_str(_require(nobj, "field", npath), f"{npath}.field")
        if field_id not in field_map:
            raise _fail(f"{npath}.field", f"unknown field {field_id!r}")
        claims = _expect_str(_optional(nobj, "claims", "covered"), f"{npath}.claims")
        if claims != "covered":
            raise _fail(f"{npath}.claims", f"only the claim 'covered' is supported, got {claims!r}")
        notices.append(Notice(notice_id, layer, rect, text, field_id, claims))
    _unique_ids(((n.id, f"{path}.notices[{j}]") for j, n in enumerate(notices)), "notice")

    return Page(
        id=page_id,
        clip=clip,
        bleed=bleed,
        header=header,
        view=view,
        layers=active_layers,
        placements=placements,
        projections=projections,
        approved=approved,
        proposed=proposed,
        text_items=tuple(sorted(text_items, key=lambda t: (t.order, t.id))),
        notices=tuple(notices),
    )


def _parse_id_list(value: Any, path: str, known: Mapping[str, Any], kind: str) -> tuple[str, ...]:
    items = _expect_list(value, path)
    out: list[str] = []
    for j, item in enumerate(items):
        identifier = _expect_str(item, f"{path}[{j}]")
        if identifier not in known:
            raise _fail(f"{path}[{j}]", f"unknown {kind} {identifier!r}")
        if identifier in out:
            raise _fail(f"{path}[{j}]", f"duplicate {kind} {identifier!r}")
        out.append(identifier)
    return tuple(out)


def load_json_file(path: str) -> Scene:
    import json
    from pathlib import Path

    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaError("$", f"invalid JSON: {exc}") from exc
    return load_dataset(data)
