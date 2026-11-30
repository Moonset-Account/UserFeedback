"""Acceptance engine.

For every page the engine builds three independent projections:

``preview``
    Interactive preview.  Visible region is the clip rectangle.
``print``
    Paged print output.  Visible region is the bleed box when the page
    declares one, otherwise the clip.
``text``
    Text assistive reading order.  The clip constrains what is visible; text
    items are additionally checked one by one against the field they claim to
    come from.

Every geometric comparison happens in *projection space*: a source rectangle
is mapped by ``layer -> ... -> view -> projection`` and so is the visible
boundary (clip or bleed) and the page header.  An opaque cover hides geometry
in that same space.  Hiding a piece of geometry in one projection therefore
says nothing about the other two, and each projection is evaluated on its own.

The engine never mutates the scene; :func:`evaluate` returns a report that
serialises to plain JSON-friendly values.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Iterable, Mapping, Sequence

from .geometry import Affine, Rect, subtract_many
from .model import (
    PROJECTIONS,
    Cover,
    Field,
    Notice,
    Page,
    Scene,
    TextItem,
)

__all__ = [
    "evaluate",
    "evaluate_page",
    "visible_region",
    "projection_space_covers",
    "build_chain",
    "ChainStep",
    "Chain",
    "PageReport",
    "Report",
]


# --------------------------------------------------------------------------
# transform chains
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ChainStep:
    """One matrix in a chain, in application order."""

    kind: str
    stage: str
    matrix: Affine
    detail: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": self.kind,
            "stage": self.stage,
            "matrix": _numbers(self.matrix.as_list()),
        }
        payload.update(self.detail)
        return payload


@dataclass(frozen=True)
class Chain:
    """Composed ``layer -> page -> projection`` transform plus its steps."""

    steps: tuple[ChainStep, ...]
    matrix: Affine

    def to_dict(self) -> dict[str, Any]:
        return {
            "matrix": _numbers(self.matrix.as_list()),
            "steps": [step.to_dict() for step in self.steps],
        }

    def matrices(self) -> list[list[int | float]]:
        return [_numbers(step.matrix.as_list()) for step in self.steps]


def _node_matrix(scene: Scene, page: Page, layer_id: str) -> tuple[Affine, list[ChainStep]]:
    """Matrix for a single node plus the non-identity steps that produced it."""
    layer = scene.layers[layer_id]
    placement = page.placements.get(layer_id)
    if placement is None or placement.is_identity():
        node = layer.transform if placement is None else placement @ layer.transform
        steps = (
            [ChainStep("layer", "intrinsic", layer.transform, {"layer": layer_id})]
            if not layer.transform.is_identity()
            else []
        )
        return node, steps
    node = placement @ layer.transform
    steps = [ChainStep("layer", "placement", placement, {"layer": layer_id})]
    if not layer.transform.is_identity():
        steps.append(ChainStep("layer", "intrinsic", layer.transform, {"layer": layer_id}))
    return node, steps


def build_chain(scene: Scene, page: Page, layer_id: str, projection: str, *, where: str) -> Chain:
    """Compose ``layer -> ... -> root -> view -> projection``.

    Steps are listed in application order: the first matrix is applied to the
    source rectangle first, the projection matrix last.  Two pages that use
    different projections therefore yield visibly different chains even when
    the layer placement is identical.
    """
    if projection not in PROJECTIONS:
        raise ValueError(f"unknown projection {projection!r}")

    steps: list[ChainStep] = []
    matrix = Affine.identity()

    chain = scene.layer_chain(layer_id, where=where)
    for node_id in chain:
        node, node_steps = _node_matrix(scene, page, node_id)
        steps.extend(node_steps)
        matrix = node @ matrix

    steps.append(ChainStep("page", "view", page.view, {}))
    matrix = page.view @ matrix

    projection_matrix = page.projection_matrix(projection)
    steps.append(
        ChainStep(
            "projection",
            projection,
            projection_matrix,
            {"projection": projection},
        )
    )
    matrix = projection_matrix @ matrix

    return Chain(tuple(steps), matrix)


def page_to_projection(scene: Scene, page: Page, projection: str) -> Affine:
    """Matrix mapping page coordinates into ``projection`` space."""
    return page.projection_matrix(projection) @ page.view


def layer_page_matrix(scene: Scene, page: Page, layer_id: str) -> Affine:
    """Matrix mapping a layer's own coordinates into page space."""
    if layer_id not in scene.layers:
        raise KeyError(f"unknown layer {layer_id!r}")
    matrix = Affine.identity()
    for node_id in scene.layer_chain(layer_id, where=f"layer {layer_id}"):
        layer = scene.layers[node_id]
        placement = page.placements.get(node_id)
        node = layer.transform if placement is None else placement @ layer.transform
        matrix = node @ matrix
    return matrix


# --------------------------------------------------------------------------
# geometry in projection space
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class VisibleRegion:
    name: str
    rect: Rect

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "rect": _numbers(self.rect.as_list())}


def visible_region(scene: Scene, page: Page, projection: str) -> VisibleRegion:
    region, name = page.region(projection)
    return VisibleRegion(name=name, rect=page_to_projection(scene, page, projection).transform_rect(region))


@dataclass(frozen=True)
class CoverGeometry:
    cover: Cover
    proposed: bool
    rect: Rect  # in projection space
    overlaps_boundary: bool

    @property
    def effective(self) -> bool:
        """A cover only hides geometry that this projection can see."""
        return self.overlaps_boundary

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.cover.id,
            "layer": self.cover.layer,
            "opaque": self.cover.opaque,
            "proposed": self.proposed,
            "visible_on": list(self.cover.visible_on),
            "rect": _numbers(self.rect.as_list()),
            "overlaps_boundary": self.overlaps_boundary,
            "effective_in_projection": self.effective,
        }


def projection_space_covers(
    scene: Scene,
    page: Page,
    projection: str,
    *,
    include_unproposed: bool = True,
) -> list[CoverGeometry]:
    """Covers relevant to ``projection``, mapped into projection space.

    A cover that falls entirely outside the visible boundary is still listed
    (so the report can say it exists) but is flagged as not effective: it
    cannot hide anything the reader could see in this projection.
    """
    boundary = visible_region(scene, page, projection).rect
    out: list[CoverGeometry] = []
    proposed_ids = set(page.proposed)
    order = list(page.proposed) + [cid for cid in scene.covers if cid not in proposed_ids]
    for cover_id in order:
        cover = scene.covers[cover_id]
        if not cover.applies_to(projection):
            continue
        proposed = cover_id in proposed_ids
        if not proposed and not include_unproposed:
            continue
        chain = build_chain(scene, page, cover.layer, projection, where=f"cover {cover_id}")
        rect = chain.matrix.transform_rect(cover.rect)
        out.append(
            CoverGeometry(cover, proposed, rect, overlaps_boundary=rect.overlaps(boundary))
        )
    return out


# --------------------------------------------------------------------------
# findings
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldFinding:
    field: Field
    placed: bool
    chain: Chain
    rect: Rect
    visible_parts: tuple[Rect, ...]
    covered_by: tuple[str, ...]
    inside_boundary: bool

    @property
    def visible(self) -> bool:
        return bool(self.visible_parts)

    @property
    def fully_covered(self) -> bool:
        """Placed inside the boundary yet nothing of it is left readable."""
        return self.inside_boundary and not self.visible_parts

    @property
    def status(self) -> str:
        if not self.placed:
            return "unplaced"
        if self.visible_parts:
            return "visible"
        return "covered" if self.inside_boundary else "outside"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.field.id,
            "label": self.field.label,
            "source_layer": self.field.layer,
            "source_rect": _numbers(self.field.rect.as_list()),
            "placed": self.placed,
            "chain": self.chain.to_dict(),
            "rect": _numbers(self.rect.as_list()),
            "status": self.status,
            "visible": self.visible,
            "fully_covered": self.fully_covered,
            "visible_parts": [_numbers(r.as_list()) for r in self.visible_parts],
            "covered_by": list(self.covered_by),
        }


@dataclass(frozen=True)
class TextFinding:
    item: TextItem
    source_field: Field | None
    placed: bool
    chain: Chain
    rect: Rect
    visible_parts: tuple[Rect, ...]
    covered_by: tuple[str, ...]
    source_matches: bool | None
    source_note: str

    @property
    def readable(self) -> bool:
        return bool(self.visible_parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.item.id,
            "order": self.item.order,
            "text": self.item.text,
            "source_layer": self.item.layer,
            "source_rect": _numbers(self.item.rect.as_list()),
            "placed": self.placed,
            "declared_source": self.item.source,
            "source_field": (
                None
                if self.source_field is None
                else {
                    "id": self.source_field.id,
                    "label": self.source_field.label,
                    "layer": self.source_field.layer,
                    "rect": _numbers(self.source_field.rect.as_list()),
                }
            ),
            "chain": self.chain.to_dict(),
            "rect": _numbers(self.rect.as_list()),
            "visible_parts": [_numbers(r.as_list()) for r in self.visible_parts],
            "covered_by": list(self.covered_by),
            "readable": self.readable,
            "source_matches_text": self.source_matches,
            "source_note": self.source_note,
        }


@dataclass(frozen=True)
class NoticeCheck:
    notice: Notice
    chain: Chain
    rect: Rect
    visible_parts: tuple[Rect, ...]
    header_rect: Rect | None
    in_header: bool
    field_status: str
    field_fully_covered: bool
    accurate: bool
    false_alarm: bool

    @property
    def verdict(self) -> str:
        if not self.in_header:
            return "not-in-header"
        if self.field_fully_covered:
            return "accurate"
        return "false-alarm"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.notice.id,
            "field": self.notice.field,
            "text": self.notice.text,
            "layer": self.notice.layer,
            "chain": self.chain.to_dict(),
            "rect": _numbers(self.rect.as_list()),
            "visible_parts": [_numbers(r.as_list()) for r in self.visible_parts],
            "header_rect": None if self.header_rect is None else _numbers(self.header_rect.as_list()),
            "in_header": self.in_header,
            "field_status": self.field_status,
            "field_fully_covered": self.field_fully_covered,
            "verdict": self.verdict,
            "accurate": self.accurate,
            "false_alarm": self.false_alarm,
        }


@dataclass(frozen=True)
class PageReport:
    page_id: str
    projection: str
    boundary: str
    boundary_rect: Rect
    covers: tuple[CoverGeometry, ...]
    fields: tuple[FieldFinding, ...]
    text: tuple[TextFinding, ...]
    notices: tuple[NoticeCheck, ...]
    shared_layers: tuple[str, ...]
    leaks: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page_id,
            "projection": self.projection,
            "boundary": self.boundary,
            "boundary_rect": _numbers(self.boundary_rect.as_list()),
            "covers": [c.to_dict() for c in self.covers],
            "fields": [f.to_dict() for f in self.fields],
            "text": [t.to_dict() for t in self.text],
            "notices": [n.to_dict() for n in self.notices],
            "shared_layers": list(self.shared_layers),
            "leaks": list(self.leaks),
        }


@dataclass(frozen=True)
class SetupVariant:
    page_id: str
    matrix: tuple[int | float, ...]
    clip: tuple[int | float, ...]
    bleed: tuple[int | float, ...] | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page_id,
            "matrix": list(self.matrix),
            "clip": list(self.clip),
            "bleed": None if self.bleed is None else list(self.bleed),
        }


@dataclass(frozen=True)
class SetupFinding:
    """One layer behaving differently on different pages.

    ``differences`` distinguishes a changed placement (rotation/translation of
    the shared layer) from a changed crop (the same placement seen through a
    different clip/bleed).  A layer can exhibit both.
    """

    layer: str
    differences: tuple[str, ...]
    variants: tuple[SetupVariant, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "differences": list(self.differences),
            "variants": [v.to_dict() for v in self.variants],
        }


@dataclass(frozen=True)
class Report:
    dataset: str
    pages: tuple[PageReport, ...]
    setups: tuple[SetupFinding, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "pages": [p.to_dict() for p in self.pages],
            "setups": [s.to_dict() for s in self.setups],
        }

    def page(self, page_id: str, projection: str) -> PageReport:
        for report in self.pages:
            if report.page_id == page_id and report.projection == projection:
                return report
        raise KeyError(f"no report for page {page_id!r} projection {projection!r}")


# --------------------------------------------------------------------------
# evaluation
# --------------------------------------------------------------------------


def evaluate(scene: Scene) -> Report:
    setups = _shared_layer_setups(scene)
    shared_by_layer = {finding.layer for finding in setups}
    pages: list[PageReport] = []
    for page in scene.pages:
        shared_here = tuple(
            layer_id for layer_id in page.layers if layer_id in shared_by_layer
        )
        for projection in PROJECTIONS:
            pages.append(evaluate_page(scene, page, projection, shared_layers=shared_here))
    return Report(dataset=scene.name, pages=tuple(pages), setups=setups)


def evaluate_page(
    scene: Scene,
    page: Page,
    projection: str,
    *,
    shared_layers: Sequence[str] = (),
) -> PageReport:
    if projection not in PROJECTIONS:
        raise ValueError(f"unknown projection {projection!r}")

    region = visible_region(scene, page, projection)
    covers = projection_space_covers(scene, page, projection)
    opaque = [c for c in covers if c.cover.opaque and c.proposed and c.effective]

    fields: list[FieldFinding] = []
    for field_id in page.approved:
        field = scene.fields[field_id]
        chain = build_chain(scene, page, field.layer, projection, where=f"field {field_id}")
        rect = chain.matrix.transform_rect(field.rect)
        placed = field.layer in page.layers
        fields.append(
            FieldFinding(
                field=field,
                placed=placed,
                chain=chain,
                rect=rect,
                visible_parts=_visible_parts(rect, region.rect, opaque) if placed else (),
                covered_by=_covered_by(rect, opaque) if placed else (),
                inside_boundary=placed and rect.intersect(region.rect) is not None,
            )
        )

    text: list[TextFinding] = []
    for item in page.text_items:
        chain = build_chain(scene, page, item.layer, projection, where=f"text {item.id}")
        rect = chain.matrix.transform_rect(item.rect)
        placed = item.layer in page.layers
        source_field = scene.fields[item.source] if item.source is not None else None
        matches, note = _check_text_source(item, source_field)
        text.append(
            TextFinding(
                item=item,
                source_field=source_field,
                placed=placed,
                chain=chain,
                rect=rect,
                visible_parts=_visible_parts(rect, region.rect, opaque) if placed else (),
                covered_by=_covered_by(rect, opaque) if placed else (),
                source_matches=matches,
                source_note=note,
            )
        )

    field_state = {finding.field.id: finding.status for finding in fields}
    notices = tuple(
        _check_notice(scene, page, projection, notice, region.rect, opaque, field_state)
        for notice in page.notices
    )
    return PageReport(
        page_id=page.id,
        projection=projection,
        boundary=region.name,
        boundary_rect=region.rect,
        covers=tuple(covers),
        fields=tuple(fields),
        text=tuple(text),
        notices=notices,
        shared_layers=tuple(shared_layers),
        leaks=_leaks(fields, text),
    )


def _leaks(
    fields: Sequence[FieldFinding], text: Sequence[TextFinding]
) -> tuple[dict[str, Any], ...]:
    """Report source-field text still readable after the field was covered.

    A text item extracted into reading order is judged on its own geometry, not
    on the field's redaction state.  When a field is fully covered yet a text
    item that claims it as its source is still readable, the cover did not hide
    the text that escaped into the reading order: that is a leak worth naming.
    """
    covered = {f.field.id: f for f in fields if f.status == "covered"}
    leaks: list[dict[str, Any]] = []
    for item in text:
        if item.source_field is None or item.source_field.id not in covered:
            continue
        if not item.readable:
            continue
        if item.source_matches is not True:
            # The readable text does not actually reproduce this field's value,
            # so it is not a leak of that field; the source note already
            # records the mismatch.
            continue
        leaks.append(
            {
                "field": item.source_field.id,
                "text_item": item.item.id,
                "text": item.item.text,
                "visible_parts": [_numbers(r.as_list()) for r in item.visible_parts],
                "covered_by": list(item.covered_by),
                "reason": "text matching this source field is still readable although the field is fully covered",
            }
        )
    return tuple(leaks)


def _visible_parts(rect: Rect, boundary: Rect, covers: Sequence[CoverGeometry]) -> tuple[Rect, ...]:
    """Pieces of ``rect`` inside ``boundary`` and outside every opaque cover."""
    clipped = rect.intersect(boundary)
    if clipped is None:
        return ()
    return tuple(subtract_many(clipped, [c.rect for c in covers]))


def _covered_by(rect: Rect, covers: Sequence[CoverGeometry]) -> tuple[str, ...]:
    return tuple(c.cover.id for c in covers if c.rect.overlaps(rect))


def _check_text_source(item: TextItem, field: Field | None) -> tuple[bool | None, str]:
    """Compare a text item with the field it claims to come from.

    The item is checked against the field's own value and geometry, never
    against the redaction state of that field on the page: an item can be
    readable while its source field is covered, and vice versa.
    """
    if item.source is None:
        return None, "text item declares no source field"
    if field is None:
        return False, "declared source field does not exist"
    if field.value != item.text:
        return False, f"text {item.text!r} differs from field {field.id!r} value {field.value!r}"
    if field.layer != item.layer:
        return (
            False,
            f"text is on layer {item.layer!r} but field {field.id!r} lives on {field.layer!r}",
        )
    if not field.rect.touches(item.rect):
        return False, "text geometry does not overlap its declared source field"
    return True, "text matches its declared source field"


def _check_notice(
    scene: Scene,
    page: Page,
    projection: str,
    notice: Notice,
    boundary: Rect,
    opaque: Sequence[CoverGeometry],
    field_state: Mapping[str, bool],
) -> NoticeCheck:
    chain = build_chain(scene, page, notice.layer, projection, where=f"notice {notice.id}")
    rect = chain.matrix.transform_rect(notice.rect)

    header_rect = None
    in_header = False
    if page.header is not None:
        header_rect = page_to_projection(scene, page, projection).transform_rect(page.header)
        # The notice must be at least partly inside the page header to count
        # as a page-head notice.
        in_header = header_rect.intersect(rect) is not None

    if notice.field in field_state:
        field_status = field_state[notice.field]
        field_fully_covered = field_status == "covered"
    else:
        # The wrongly hidden field need not be approved for this page.
        field = scene.fields[notice.field]
        field_chain = build_chain(scene, page, field.layer, projection, where=f"notice {notice.id}")
        field_rect = field_chain.matrix.transform_rect(field.rect)
        if field.layer not in page.layers:
            field_status = "unplaced"
        else:
            inside = field_rect.intersect(boundary) is not None
            parts = _visible_parts(field_rect, boundary, opaque)
            if parts:
                field_status = "visible"
            elif inside:
                field_status = "covered"
            else:
                field_status = "outside"
        field_fully_covered = field_status == "covered"

    false_alarm = in_header and not field_fully_covered
    accurate = in_header and field_fully_covered
    return NoticeCheck(
        notice=notice,
        chain=chain,
        rect=rect,
        visible_parts=_visible_parts(rect, boundary, opaque),
        header_rect=header_rect,
        in_header=in_header,
        field_status=field_status,
        field_fully_covered=field_fully_covered,
        accurate=accurate,
        false_alarm=false_alarm,
    )


# --------------------------------------------------------------------------
# shared-layer setups across pages
# --------------------------------------------------------------------------


def _shared_layer_setups(scene: Scene) -> tuple[SetupFinding, ...]:
    """Detect one layer behaving differently on different pages.

    Each page records the layer's page-space matrix and that page's crop
    (clip and bleed).  Placements are compared separately from crops so that
    "same shared layer, different crop per page" is reported as a crop
    difference rather than being folded into the placement check.
    """
    per_layer: dict[str, list[SetupVariant]] = {}
    for page in scene.pages:
        for layer_id in page.layers:
            matrix = layer_page_matrix(scene, page, layer_id)
            per_layer.setdefault(layer_id, []).append(
                SetupVariant(
                    page_id=page.id,
                    matrix=tuple(_numbers(matrix.as_list())),
                    clip=tuple(_numbers(page.clip.as_list())),
                    bleed=None if page.bleed is None else tuple(_numbers(page.bleed.as_list())),
                )
            )

    findings: list[SetupFinding] = []
    for layer_id, variants in per_layer.items():
        if len(variants) < 2:
            continue
        differences: list[str] = []
        if len({v.matrix for v in variants}) > 1:
            differences.append("placement")
        if len({(v.clip, v.bleed) for v in variants}) > 1:
            differences.append("crop")
        if differences:
            findings.append(SetupFinding(layer_id, tuple(differences), tuple(variants)))
    return tuple(findings)


# --------------------------------------------------------------------------
# JSON-friendly numbers
# --------------------------------------------------------------------------


def _number(value: Fraction) -> int | float:
    return int(value) if value.denominator == 1 else float(value)


def _numbers(values: Iterable[Fraction]) -> list[int | float]:
    return [_number(v) for v in values]
