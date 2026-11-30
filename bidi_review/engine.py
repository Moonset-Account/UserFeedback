"""Core engine: validation, L2-style reordering and visual->logical mapping."""

from __future__ import annotations

from .models import (
    FieldBoundary,
    FragmentOccurrence,
    FragmentResult,
    InputError,
    IsolateSpan,
    LogicalInput,
    LogicalRange,
    ReviewStatus,
    SelectionResult,
    VisualCell,
    VisualLine,
    _Cluster,
    _Isolate,
)

ROOT_ID = -1


# --------------------------------------------------------------------------- #
# Validation and internal model construction
# --------------------------------------------------------------------------- #
def build_internal(data: LogicalInput) -> tuple[list[_Cluster], dict[int, _Isolate]]:
    """Validate the logical input and build cluster + isolate records."""

    if not isinstance(data, LogicalInput):
        raise InputError("data must be a LogicalInput instance")

    n = len(data.text)
    if n == 0:
        raise InputError("text must not be empty")
    if len(data.fields) != n:
        raise InputError("fields length must equal text length")
    if len(data.levels) != n:
        raise InputError("levels length must equal text length")
    if any(not isinstance(f, str) or not f for f in data.fields):
        raise InputError("every field id must be a non-empty string")
    if any(not isinstance(lv, int) or isinstance(lv, bool) or lv < 0 for lv in data.levels):
        raise InputError("every level must be a non-negative integer")

    starts = list(data.cluster_starts)
    if not starts or starts[0] != 0:
        raise InputError("cluster_starts must start at 0")
    if any(starts[i] >= starts[i + 1] for i in range(len(starts) - 1)):
        raise InputError("cluster_starts must be strictly increasing")
    if starts[-1] >= n:
        raise InputError("cluster start offsets must stay inside the text")
    starts.append(n)  # sentinel -> cluster end offsets

    # cluster id for every character offset
    cluster_of: list[int] = []
    cid = 0
    for i in range(n):
        if cid + 1 < len(starts) and i >= starts[cid + 1]:
            cid += 1
        cluster_of.append(cid)

    clusters: list[_Cluster] = []
    for cid, cs in enumerate(starts[:-1]):
        ce = starts[cid + 1]
        level = data.levels[cs]
        field = data.fields[cs]
        if any(data.levels[i] != level for i in range(cs, ce)):
            raise InputError(f"cluster [{cs},{ce}) mixes embedding levels")
        if any(data.fields[i] != field for i in range(cs, ce)):
            raise InputError(f"cluster [{cs},{ce}) mixes source fields")
        clusters.append(
            _Cluster(
                start=cs,
                end=ce,
                field=field,
                level=level,
                isolate_id=ROOT_ID,
                chars=data.text[cs:ce],
            )
        )

    isolates = _validate_isolates(data.isolates, starts, n)
    real_isolates = [iso for iso in isolates.values() if iso.span_id != ROOT_ID]
    for iso in real_isolates:
        if iso.outer_level is None:  # type: ignore[comparison-overlap]
            iso.outer_level = data.levels[iso.start]
        elif not isinstance(iso.outer_level, int) or iso.outer_level < 0:
            raise InputError("isolate outer_level must be a non-negative integer")

    # Assign every cluster to its *innermost* containing isolate.  Walk the
    # spans in nesting order and keep the smallest containing span per offset:
    # a nested span is strictly shorter than its parent, so comparing lengths
    # is unambiguous for a valid isolate tree.
    for cid, cl in enumerate(clusters):
        owner = ROOT_ID
        owner_len = n + 1
        for iso in real_isolates:
            if iso.start <= cl.start and cl.end <= iso.end:
                length = iso.end - iso.start
                if length < owner_len:
                    owner, owner_len = iso.span_id, length
        cl.isolate_id = owner

    return clusters, isolates

def _validate_isolates(
    raw: tuple[IsolateSpan, ...], cluster_ends: list[int], n: int
) -> dict[int, _Isolate]:
    """Validate isolate spans and build the isolate tree.

    Spans are sorted by start offset; a stack tracks the open nesting chain.
    Partial overlap is rejected, nesting is accepted, sibling spans are kept
    in start order.
    """

    spans = sorted(raw, key=lambda s: (s.start, s.end))
    records: dict[int, _Isolate] = {
        ROOT_ID: _Isolate(
            span_id=ROOT_ID, start=0, end=n, outer_level=0, parent_id=-2
        )
    }
    # Open nesting chain as (span, span_id); the sentinel root covers [0, n).
    stack: list[tuple[IsolateSpan, int]] = [(IsolateSpan(0, n), ROOT_ID)]
    last_sibling_end: dict[int, int] = {}  # parent id -> last sibling end

    for span in spans:
        if not isinstance(span, IsolateSpan):
            raise InputError("isolates must be IsolateSpan instances")
        s, e = span.start, span.end
        if not (isinstance(s, int) and isinstance(e, int)):
            raise InputError("isolate offsets must be integers")
        if s >= e or s < 0 or e > n:
            raise InputError(f"invalid isolate span [{s},{e})")

        while len(stack) > 1 and stack[-1][0].end <= s:
            stack.pop()
        parent_span, parent_id = stack[-1]

        if not (parent_span.start <= s and e <= parent_span.end):
            raise InputError(f"isolate [{s},{e}) partially overlaps another isolate")
        prev_end = last_sibling_end.get(parent_id)
        if prev_end is not None and s < prev_end:
            raise InputError(f"isolate [{s},{e}) partially overlaps another isolate")

        span_id = len(records) - 1  # exclude the ROOT sentinel
        records[span_id] = _Isolate(
            span_id=span_id,
            start=s,
            end=e,
            outer_level=span.outer_level,
            parent_id=parent_id,
        )
        records[parent_id].child_ids.append(span_id)
        last_sibling_end[parent_id] = e
        stack.append((span, span_id))

    # Cluster boundaries cannot cut isolates: every isolate edge is a cluster edge.
    edges = {0, n, *cluster_ends[:-1]}
    for rec in records.values():
        if rec.start not in edges or rec.end not in edges:
            raise InputError(
                f"isolate [{rec.start},{rec.end}) must start and end on a cluster boundary"
            )
    return records


# --------------------------------------------------------------------------- #
# L2 reordering: highest level down to 1, reverse runs at level >= current
# --------------------------------------------------------------------------- #
def _reverse_runs(unit_levels: list[int], unit_ids: list[int]) -> list[int]:
    """UBA rule L2 applied to one flat sequence of ordered units."""

    if not unit_levels:
        return list(unit_ids)
    top = max(unit_levels)
    ordered = list(unit_ids)
    for level in range(top, 0, -1):  # even levels become harmless no-ops
        i = 0
        while i < len(ordered):
            if unit_levels[i] < level:
                i += 1
                continue
            j = i
            while j < len(ordered) and unit_levels[j] >= level:
                j += 1
            ordered[i:j] = reversed(ordered[i:j])
            i = j
    return ordered


def _build_units(
    clusters: list[_Cluster], isolates: dict[int, _Isolate]
) -> None:
    """Attach cluster ids / child isolate ids to each isolate, root included."""

    if ROOT_ID not in isolates:
        isolates[ROOT_ID] = _Isolate(
            span_id=ROOT_ID,
            start=0,
            end=_last_end(clusters),
            outer_level=0,
            parent_id=-2,
        )
    root_rec = isolates[ROOT_ID]
    root_rec.start = 0
    root_rec.end = _last_end(clusters)

    # Each cluster belongs to its innermost containing isolate; that owner was
    # stamped during build_internal, so simply bucket clusters by owner.
    for cid, cl in enumerate(clusters):
        isolates[cl.isolate_id].cluster_ids.append(cid)

    # Children were appended in span-start order; sort to be explicit.
    for rec in isolates.values():
        rec.child_ids.sort(key=lambda cid: isolates[cid].start)
        rec.cluster_ids.sort()


def _last_end(clusters: list[_Cluster]) -> int:
    return clusters[-1].end if clusters else 0


def reorder(data: LogicalInput) -> dict[int, list[int]]:
    """Reorder every isolate (and the root) independently.

    Returns a mapping ``isolate_id -> visual unit-id list`` where a unit id is
    either a cluster id (non-negative) or a negative child-isolate token
    ``-(child_id + 1)``.  Each isolate therefore participates as one atomic
    unit in its parent's ordering.
    """

    clusters, isolates = build_internal(data)
    _build_units(clusters, isolates)

    visual: dict[int, list[int]] = {}

    def visit(iso_id: int) -> None:
        rec = isolates[iso_id]
        for child in rec.child_ids:
            visit(child)

        # Positional merge of the isolate's own clusters and its atomic child
        # isolates, both already in logical order.  A child occupies the slot
        # of its start offset; clusters never overlap a child span because the
        # innermost-isolate assignment moved those clusters to the child.
        pieces: list[tuple[int, int, int]] = []  # (position, level, token)
        for cid in rec.cluster_ids:
            pieces.append((clusters[cid].start, clusters[cid].level, cid))
        for child in rec.child_ids:
            child_rec = isolates[child]
            pieces.append(
                (child_rec.start, child_rec.outer_level, -(child + 1))
            )
        pieces.sort(key=lambda item: item[0])

        units = [token for _, _, token in pieces]
        levels = [level for _, level, _ in pieces]
        visual[iso_id] = _reverse_runs(levels, units)

    visit(ROOT_ID)
    return visual


# --------------------------------------------------------------------------- #
# Flatten visual units into per-character cells
# --------------------------------------------------------------------------- #
def render_visual(data: LogicalInput) -> VisualLine:
    """Produce the visual line and keep full provenance for every cell."""

    clusters, isolates = build_internal(data)
    visual = reorder(data)

    cells: list[VisualCell] = []

    def emit(iso_id: int) -> None:
        for token in visual[iso_id]:
            if token < 0:
                emit(-(token + 1))  # expand the atomic isolate in place
            else:
                cl = clusters[token]
                for offset in range(cl.start, cl.end):
                    cells.append(
                        VisualCell(
                            char=data.text[offset],
                            logical_index=offset,
                            level=data.levels[offset],
                            field=cl.field,
                            cluster_id=token,
                            isolate_id=cl.isolate_id,
                        )
                    )

    emit(ROOT_ID)

    visual_text = "".join(cell.char for cell in cells)
    cluster_ids = tuple(dict.fromkeys(cell.cluster_id for cell in cells))

    boundaries: list[FieldBoundary] = []
    for i in range(1, len(cells)):
        if cells[i - 1].field != cells[i].field:
            boundaries.append(
                FieldBoundary(
                    visual_offset=i,
                    left_field=cells[i - 1].field,
                    right_field=cells[i].field,
                )
            )

    return VisualLine(
        visual_text=visual_text,
        cells=tuple(cells),
        cluster_ids=cluster_ids,
        field_boundaries=tuple(boundaries),
    )


# --------------------------------------------------------------------------- #
# Visual selection -> logical field ranges
# --------------------------------------------------------------------------- #
def resolve_selection(
    data: LogicalInput, visual_start: int, visual_end: int
) -> SelectionResult:
    """Map a half-open visual selection back to logical field ranges.

    Endpoints touching part of a combining-character cluster are expanded to
    the whole cluster.  A visually continuous selection spanning more than one
    source field is suspended and every crossed boundary is reported.
    """

    line = render_visual(data)
    n_cells = len(line.cells)
    if not isinstance(visual_start, int) or not isinstance(visual_end, int):
        raise InputError("selection offsets must be integers")
    if visual_start < 0 or visual_end < 0 or visual_start > n_cells or visual_end > n_cells:
        raise InputError("selection offsets are outside the visual line")
    if visual_start > visual_end:  # be forgiving about drag direction
        visual_start, visual_end = visual_end, visual_start
    if visual_start == visual_end:
        return SelectionResult(
            status=ReviewStatus.OUT_OF_RANGE,
            visual_start=visual_start,
            visual_end=visual_end,
        )

    raw_start, raw_end = visual_start, visual_end

    # Snap to whole clusters using cluster start/end positions in visual order.
    first_cluster = line.cells[visual_start].cluster_id
    last_cluster = line.cells[visual_end - 1].cluster_id

    vs = visual_start
    while vs > 0 and line.cells[vs - 1].cluster_id == first_cluster:
        vs -= 1
    ve = visual_end
    while ve < n_cells and line.cells[ve].cluster_id == last_cluster:
        ve += 1
    snapped = (vs, ve) != (raw_start, raw_end)

    touched = line.cells[vs:ve]
    crossed = tuple(
        b for b in line.field_boundaries if vs < b.visual_offset < ve
    )
    fields_in_order = list(dict.fromkeys(cell.field for cell in touched))

    if len(fields_in_order) > 1:
        return SelectionResult(
            status=ReviewStatus.SUSPENDED_CROSS_FIELD,
            visual_start=vs,
            visual_end=ve,
            snapped=snapped,
            field_boundaries=crossed,
        )

    target = fields_in_order[0]
    logical_ranges = _logical_ranges(line, touched, target)
    return SelectionResult(
        status=ReviewStatus.OK,
        logical_ranges=logical_ranges,
        visual_start=vs,
        visual_end=ve,
        snapped=snapped,
    )


def _logical_ranges(
    line: VisualLine, touched: tuple[VisualCell, ...], field: str
) -> tuple[LogicalRange, ...]:
    """Collect touched logical positions of one field and merge adjacency."""

    own = [cell for cell in touched if cell.field == field]
    if not own:
        return ()
    cluster_of_index = {cell.logical_index: cell.cluster_id for cell in line.cells}
    positions = sorted(cell.logical_index for cell in own)

    ranges: list[LogicalRange] = []
    run_start = prev = positions[0]
    for pos in positions[1:]:
        if pos == prev + 1:
            prev = pos
            continue
        ranges.append(
            LogicalRange(
                field=field,
                start=run_start,
                end=prev + 1,
                cluster_start=cluster_of_index[run_start],
                cluster_end=cluster_of_index[prev] + 1,
            )
        )
        run_start = prev = pos
    ranges.append(
        LogicalRange(
            field=field,
            start=run_start,
            end=prev + 1,
            cluster_start=cluster_of_index[run_start],
            cluster_end=cluster_of_index[prev] + 1,
        )
    )
    return tuple(ranges)


# --------------------------------------------------------------------------- #
# Screen-reader fragment -> all matching visual occurrences
# --------------------------------------------------------------------------- #
def resolve_fragment(data: LogicalInput, fragment: str) -> FragmentResult:
    """Find every visual occurrence of a screen-reader fragment.

    Equal text coming from different source fields yields separate
    occurrences; none of them is silently preferred.  Occurrences whose match
    cuts a cluster in half are snapped before mapping.
    """

    if not isinstance(fragment, str) or fragment == "":
        raise InputError("fragment must be a non-empty string")

    line = render_visual(data)
    visual_text = line.visual_text
    occurrences: list[FragmentOccurrence] = []
    any_snapped = False
    start = 0
    while True:
        idx = visual_text.find(fragment, start)
        if idx < 0:
            break
        end = idx + len(fragment)
        result = resolve_selection(data, idx, end)
        any_snapped = any_snapped or result.snapped
        occurrences.append(
            FragmentOccurrence(visual_start=idx, visual_end=end, result=result)
        )
        start = idx + 1  # allow overlapping matches

    if not occurrences:
        return FragmentResult(fragment=fragment)

    # Aggregate status: any suspended occurrence makes the overall answer
    # suspended; otherwise ok.
    status = (
        ReviewStatus.SUSPENDED_CROSS_FIELD
        if any(o.result.status == ReviewStatus.SUSPENDED_CROSS_FIELD for o in occurrences)
        else ReviewStatus.OK
    )
    return FragmentResult(
        fragment=fragment,
        occurrences=tuple(occurrences),
        status=status,
        snapped=any_snapped,
    )
