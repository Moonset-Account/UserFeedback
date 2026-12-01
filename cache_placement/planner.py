"""Offline memory placement engine.

The engine assigns synthetic physical page frames to VM page requests under
LLC slice/set isolation constraints:

* every frame's full :class:`~cache_placement.cache.Footprint` is computed --
  head colours are never used as a shortcut;
* requests belonging to *distrusting* groups may never occupy the same
  ``(slice, set)`` pair.  Groups named together in an :class:`ImagePolicy`
  trust each other and may share the policy's read-only image frames;
* huge-page requests are naturally aligned windows of consecutive normal
  frames.  A window placement keeps the huge page; a scattered placement
  degrades it.  The search maximises the number of retained huge pages;
* when no placement exists, an independently re-checked inclusion-minimal
  subset of mutually exclusive requests is returned.

The candidate pool is limited to 24 frames, so an exhaustive MRV backtracking
search with branch-and-bound is sufficient and gives a provable optimum.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Optional

from .cache import CacheTopology, Footprint

PAGE_NORMAL = "normal"
PAGE_HUGE = "huge"
_VALID_PAGE_TYPES = frozenset({PAGE_NORMAL, PAGE_HUGE})

MAX_CANDIDATE_FRAMES = 24


# ---------------------------------------------------------------------------
# Input model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Frame:
    """One synthetic physical page frame.

    Attributes:
        frame_id: Unique stable identifier.
        base: Physical base address (multiple of the cache line size).
        size: Frame size in bytes (equals the configured normal page size).
        shared_image: ``None`` for a private frame, otherwise the read-only
            image name the frame is registered to carry.
    """

    frame_id: str
    base: int
    size: int
    shared_image: Optional[str] = None


@dataclass(frozen=True)
class PageRequest:
    """One VM page request.

    Attributes:
        request_id: Unique stable identifier.
        group_id: Owning confidential-VM group.
        page_type: :data:`PAGE_NORMAL` or :data:`PAGE_HUGE`.
        page_count: Number of normal frames (1 for an ordinary page; a huge
            request consumes ``huge_page_size / normal_page_size`` frames).
        fixed_frame: When set, the request is pinned: a normal request must
            occupy this exact frame; a huge request must occupy the naturally
            aligned contiguous window starting at this frame.
        image: When set, the request needs this shared read-only image and may
            only use frames registered for that same image.
    """

    request_id: str
    group_id: str
    page_type: str = PAGE_NORMAL
    page_count: int = 1
    fixed_frame: Optional[str] = None
    image: Optional[str] = None


@dataclass(frozen=True)
class ImagePolicy:
    """A shared read-only image and the groups allowed to share its frames."""

    image: str
    groups: tuple[str, ...]


@dataclass(frozen=True)
class PlannerConfig:
    """All inputs to the placement engine."""

    topology: CacheTopology
    frames: tuple[Frame, ...]
    requests: tuple[PageRequest, ...]
    image_policies: tuple[ImagePolicy, ...] = ()
    normal_page_size: int = 4096
    huge_page_size: int = 2 * 1024 * 1024


# ---------------------------------------------------------------------------
# Output model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RequestPlacement:
    request_id: str
    group_id: str
    frame_ids: tuple[str, ...]
    frame_bases: tuple[int, ...]
    image: Optional[str]
    retained_huge: bool
    degraded_huge: bool
    footprint_pairs: tuple[tuple[int, int], ...]

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "group_id": self.group_id,
            "frame_ids": list(self.frame_ids),
            "frame_bases": list(self.frame_bases),
            "image": self.image,
            "retained_huge": self.retained_huge,
            "degraded_huge": self.degraded_huge,
            "footprint_pairs": [list(pair) for pair in self.footprint_pairs],
        }


@dataclass(frozen=True)
class WitnessPair:
    """One concrete collision line from each of two groups on one (slice,set)."""

    group_a: str
    group_b: str
    slice_id: int
    set_id: int
    address_a: int
    address_b: int
    request_a: str
    request_b: str

    def to_dict(self) -> dict:
        return {
            "group_a": self.group_a,
            "group_b": self.group_b,
            "slice_id": self.slice_id,
            "set_id": self.set_id,
            "address_a": self.address_a,
            "address_b": self.address_b,
            "request_a": self.request_a,
            "request_b": self.request_b,
        }


@dataclass(frozen=True)
class GroupIntersection:
    """The full shared-set record of one pair of groups."""

    group_a: str
    group_b: str
    shared_sets: tuple[tuple[int, int], ...]
    witnesses: tuple[WitnessPair, ...]

    def to_dict(self) -> dict:
        return {
            "group_a": self.group_a,
            "group_b": self.group_b,
            "shared_sets": [list(pair) for pair in self.shared_sets],
            "witnesses": [w.to_dict() for w in self.witnesses],
        }


@dataclass(frozen=True)
class ConflictCore:
    """Inclusion-minimal infeasible request subset with evidence."""

    request_ids: tuple[str, ...]
    reason: str
    detail: str
    exclusive_pairs: tuple[tuple[str, str], ...]
    minimal_verified: bool

    def to_dict(self) -> dict:
        return {
            "request_ids": list(self.request_ids),
            "reason": self.reason,
            "detail": self.detail,
            "exclusive_pairs": [list(pair) for pair in self.exclusive_pairs],
            "minimal_verified": self.minimal_verified,
        }


@dataclass(frozen=True)
class PlacementReport:
    feasible: bool
    reason: Optional[str]
    placements: tuple[RequestPlacement, ...]
    group_sets: dict[str, dict[int, tuple[int, ...]]]
    intersections: tuple[GroupIntersection, ...]
    retained_huge_pages: int
    total_huge_requests: int
    conflict: Optional[ConflictCore]
    candidate_frames: int

    def to_dict(self) -> dict:
        return {
            "feasible": self.feasible,
            "reason": self.reason,
            "placements": [p.to_dict() for p in self.placements],
            "group_sets": {
                group: {str(slice_id): list(sets) for slice_id, sets in slices.items()}
                for group, slices in self.group_sets.items()
            },
            "intersections": [i.to_dict() for i in self.intersections],
            "retained_huge_pages": self.retained_huge_pages,
            "total_huge_requests": self.total_huge_requests,
            "conflict": None if self.conflict is None else self.conflict.to_dict(),
            "candidate_frames": self.candidate_frames,
        }


# ---------------------------------------------------------------------------
# Internal search structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _FrameInfo:
    frame: Frame
    footprint: Footprint
    pairs: frozenset[tuple[int, int]]


@dataclass(frozen=True)
class _Move:
    """One concrete frame consumption of a search unit."""

    frame_ids: tuple[str, ...]
    pairs: frozenset[tuple[int, int]]
    retained: bool  # counts as a retained huge page


@dataclass
class _Unit:
    """A search decision: one normal request, one huge parent, or a child."""

    unit_id: str
    request_id: str
    group_id: str
    image: Optional[str]
    is_huge_parent: bool
    moves: list[_Move]
    children: list["_Unit"] = field(default_factory=list)
    child_ids: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def _validate(config: PlannerConfig) -> None:
    topo = config.topology
    if not isinstance(topo, CacheTopology):
        raise ValueError("config.topology must be a CacheTopology")
    if not config.frames:
        raise ValueError("at least one candidate frame is required")
    if len(config.frames) > MAX_CANDIDATE_FRAMES:
        raise ValueError(
            f"at most {MAX_CANDIDATE_FRAMES} candidate frames are supported "
            f"(got {len(config.frames)})"
        )
    nps, hps = config.normal_page_size, config.huge_page_size
    if nps <= 0 or nps % topo.line_size:
        raise ValueError("normal_page_size must be a positive line-size multiple")
    if hps <= 0 or hps % nps:
        raise ValueError("huge_page_size must be a positive multiple of normal_page_size")
    if hps % topo.line_size:
        raise ValueError("huge_page_size must be a multiple of the cache line size")

    frame_ids: set[str] = set()
    ranges: list[tuple[int, int]] = []
    image_names = {p.image for p in config.image_policies}
    if len(image_names) != len(config.image_policies):
        raise ValueError("image policy names must be unique")
    for frame in config.frames:
        if frame.frame_id in frame_ids:
            raise ValueError(f"duplicate frame id {frame.frame_id}")
        frame_ids.add(frame.frame_id)
        if frame.base < 0 or frame.size != nps:
            raise ValueError(
                f"frame {frame.frame_id}: base must be >= 0 and size must equal "
                f"normal_page_size ({nps})"
            )
        if frame.base % topo.line_size:
            raise ValueError(f"frame {frame.frame_id}: base must be line aligned")
        if frame.shared_image is not None and frame.shared_image not in image_names:
            raise ValueError(
                f"frame {frame.frame_id}: shared image {frame.shared_image!r} "
                f"has no ImagePolicy"
            )
        ranges.append((frame.base, frame.base + frame.size))
    for (b1, e1), (b2, e2) in combinations(sorted(ranges), 2):
        if b2 < e1 and b1 < e2:
            raise ValueError(f"physical frames overlap: [{b1},{e1}) vs [{b2},{e2})")

    req_ids: set[str] = set()
    groups: set[str] = set()
    for req in config.requests:
        if req.request_id in req_ids:
            raise ValueError(f"duplicate request id {req.request_id}")
        req_ids.add(req.request_id)
        if not req.group_id:
            raise ValueError(f"request {req.request_id}: group_id is required")
        groups.add(req.group_id)
        if req.page_type not in _VALID_PAGE_TYPES:
            raise ValueError(
                f"request {req.request_id}: page_type must be PAGE_NORMAL/PAGE_HUGE"
            )
        if req.page_count < 1:
            raise ValueError(f"request {req.request_id}: page_count must be >= 1")
        if req.page_type == PAGE_NORMAL and req.page_count != 1:
            raise ValueError(
                f"request {req.request_id}: normal requests occupy exactly one frame"
            )
        if req.fixed_frame is not None and req.fixed_frame not in frame_ids:
            raise ValueError(
                f"request {req.request_id}: fixed frame {req.fixed_frame!r} unknown"
            )
        if req.image is not None and req.image not in image_names:
            raise ValueError(
                f"request {req.request_id}: image {req.image!r} has no ImagePolicy"
            )
    for policy in config.image_policies:
        if not policy.groups:
            raise ValueError(f"image policy {policy.image!r}: groups must be non-empty")
        for group in policy.groups:
            if group not in groups:
                raise ValueError(
                    f"image policy {policy.image!r}: unknown group {group!r}"
                )
    # A request using an image must belong to a group declared by its policy.
    policy_of = {p.image: p for p in config.image_policies}
    for req in config.requests:
        if req.image is not None and req.group_id not in policy_of[req.image].groups:
            raise ValueError(
                f"request {req.request_id}: group {req.group_id!r} is not allowed to "
                f"use image {req.image!r}"
            )


# ---------------------------------------------------------------------------
# Unit / move construction
# ---------------------------------------------------------------------------
def _eligible_infos(config: PlannerConfig, req: PageRequest, infos,
                    respect_fixed: bool = True) -> list:
    """Frames the request may use based on private/shared-image eligibility.

    ``respect_fixed`` is ``False`` for huge-window discovery: a pinned huge
    request names the window's *starting* frame, but still consumes the whole
    contiguous aligned window following it.
    """
    out = []
    for info in infos:
        if req.image is None:
            if info.frame.shared_image is not None:
                continue
        elif info.frame.shared_image != req.image:
            continue
        if respect_fixed and req.fixed_frame is not None \
                and info.frame.frame_id != req.fixed_frame:
            continue
        out.append(info)
    return out


def _build_units(config: PlannerConfig) -> list[_Unit]:
    topo = config.topology
    infos = []
    for frame in config.frames:
        footprint = topo.footprint(frame.base, frame.size)
        infos.append(_FrameInfo(frame=frame, footprint=footprint,
                                pairs=footprint.pairs()))
    huge_slots = config.huge_page_size // config.normal_page_size
    units: list[_Unit] = []

    for req in config.requests:
        if req.page_type == PAGE_NORMAL:
            eligible = _eligible_infos(config, req, infos)
            moves = [
                _Move(
                    frame_ids=(info.frame.frame_id,),
                    pairs=info.pairs,
                    retained=False,
                )
                for info in eligible
            ]
            units.append(
                _Unit(
                    unit_id=req.request_id,
                    request_id=req.request_id,
                    group_id=req.group_id,
                    image=req.image,
                    is_huge_parent=False,
                    moves=moves,
                )
            )
            continue

        # Huge request: discover windows over all image-eligible frames so a
        # fixed starting frame can still pull in its full contiguous window.
        eligible = _eligible_infos(config, req, infos, respect_fixed=False)
        windows = _aligned_windows(config, req, eligible, huge_slots)
        if req.fixed_frame is not None:
            windows = [m for m in windows if m.frame_ids[0] == req.fixed_frame]
        parent = _Unit(
            unit_id=req.request_id,
            request_id=req.request_id,
            group_id=req.group_id,
            image=req.image,
            is_huge_parent=True,
            moves=windows,
        )
        if req.fixed_frame is None:
            children = []
            child_eligible = _eligible_infos(config, req, infos)
            for slot in range(huge_slots):
                child = _Unit(
                    unit_id=f"{req.request_id}#deg{slot}",
                    request_id=req.request_id,
                    group_id=req.group_id,
                    image=req.image,
                    is_huge_parent=False,
                    moves=[
                        _Move(
                            frame_ids=(info.frame.frame_id,),
                            pairs=info.pairs,
                            retained=False,
                        )
                        for info in child_eligible
                    ],
                )
                children.append(child)
            parent.children = children
            parent.child_ids = tuple(c.unit_id for c in children)
        units.append(parent)
    return units


def _aligned_windows(
    config: PlannerConfig,
    req: PageRequest,
    eligible: list[_FrameInfo],
    huge_slots: int,
) -> list[_Move]:
    """Naturally aligned contiguous windows of ``huge_slots`` eligible frames."""
    by_id = {info.frame.frame_id: info for info in eligible}
    moves: list[_Move] = []
    seen: set[tuple[str, ...]] = set()
    # Deterministic window order: by starting frame id (frames are input order).
    for start in eligible:
        window_ids: list[str] = []
        cur_base = start.frame.base
        ok = True
        for _ in range(huge_slots):
            match = next(
                (
                    info
                    for info in eligible
                    if info.frame.base == cur_base
                ),
                None,
            )
            if match is None:
                ok = False
                break
            window_ids.append(match.frame.frame_id)
            cur_base += config.normal_page_size
        if not ok:
            continue
        key = tuple(window_ids)
        if key in seen:
            continue
        if start.frame.base % config.huge_page_size != 0:
            continue
        seen.add(key)
        pairs: set[tuple[int, int]] = set()
        for fid in window_ids:
            pairs |= by_id[fid].pairs
        moves.append(
            _Move(frame_ids=key, pairs=frozenset(pairs), retained=True)
        )
    return moves


# ---------------------------------------------------------------------------
# Backtracking search
# ---------------------------------------------------------------------------
class _Search:
    def __init__(self, config: PlannerConfig, units: list[_Unit], trust_map):
        self.config = config
        # Degraded huge-page children are not top-level units but must still
        # be resolvable by unit id once they enter the decision pool.
        self.units_by_id = {u.unit_id: u for u in units}
        for unit in units:
            for child in unit.children:
                self.units_by_id[child.unit_id] = child
        self.trust_map = trust_map
        self._top_level_ids = tuple(u.unit_id for u in units)
        self.best_score = -1
        self.best_assignment: Optional[dict[str, _Move]] = None

    def run(self, feasibility_only: bool, ignore_set_conflicts: bool) -> bool:
        pool = set(self._top_level_ids)
        self._backtrack(
            pool=pool,
            used_frames={},
            group_pairs={},
            assignment={},
            retained=0,
            feasibility_only=feasibility_only,
            ignore_set_conflicts=ignore_set_conflicts,
        )
        return self.best_assignment is not None

    def _legal(
        self,
        unit: _Unit,
        move: _Move,
        used_frames: dict[str, str],
        group_pairs: dict[str, set[tuple[int, int]]],
        ignore_set_conflicts: bool,
    ) -> bool:
        # Frame exclusivity: a frame already consumed by this same request
        # (e.g. two degraded huge-page children) can never be taken twice;
        # otherwise a read-only image frame may be shared only by requests
        # carrying the same declared image.  Private frames are exclusive.
        for fid in move.frame_ids:
            owner = used_frames.get(fid)
            if owner is None:
                continue
            owner_unit = self.units_by_id[owner]
            if owner_unit.request_id == unit.request_id:
                return False
            if unit.image is None or owner_unit.image != unit.image:
                return False
        if not ignore_set_conflicts:
            for other_group, pairs in group_pairs.items():
                if other_group == unit.group_id:
                    continue
                if other_group in self.trust_map.get(unit.group_id, frozenset()):
                    continue
                if move.pairs & pairs:
                    return False
        return True

    def _backtrack(
        self,
        pool: set[str],
        used_frames: dict[str, str],
        group_pairs: dict[str, set[tuple[int, int]]],
        assignment: dict[str, _Move],
        retained: int,
        feasibility_only: bool,
        ignore_set_conflicts: bool,
    ) -> None:
        if not pool:
            if retained > self.best_score:
                self.best_score = retained
                self.best_assignment = dict(assignment)
            return
        # Upper bound on retained huge pages: one per huge parent that has not
        # yet been decided.  A degraded parent leaves its children in the pool
        # but is no longer undecided, so the bound must count parents, not
        # pool members.
        undecided_parents = sum(
            1
            for uid in self._top_level_ids
            if self.units_by_id[uid].is_huge_parent and uid not in assignment
        )
        upper = retained + undecided_parents
        if not feasibility_only and upper <= self.best_score:
            return

        # MRV: unit with the fewest currently legal moves.
        chosen: Optional[_Unit] = None
        chosen_legal: list[_Move] = []
        for uid in pool:
            unit = self.units_by_id[uid]
            legal = [m for m in unit.moves if self._legal(
                unit, m, used_frames, group_pairs, ignore_set_conflicts)]
            if unit.is_huge_parent and unit.children:
                # Degradation is one additional, always-available branch.
                legal.append(_DEGRADED_MOVE)
            if chosen is None or len(legal) < len(chosen_legal):
                chosen, chosen_legal = unit, legal
                if len(legal) == 0:
                    break
        if not chosen_legal:
            return

        for move in chosen_legal:
            new_pool = set(pool)
            new_pool.discard(chosen.unit_id)
            new_used = dict(used_frames)
            new_groups = {g: set(p) for g, p in group_pairs.items()}
            new_assignment = dict(assignment)

            if move is _DEGRADED_MOVE:
                for child in chosen.children:
                    new_pool.add(child.unit_id)
                new_assignment[chosen.unit_id] = _DEGRADED_RECORD
                child_retained = retained
            else:
                for fid in move.frame_ids:
                    new_used[fid] = chosen.unit_id
                new_groups.setdefault(chosen.group_id, set()).update(move.pairs)
                new_assignment[chosen.unit_id] = move
                child_retained = retained + (1 if move.retained else 0)

            self._backtrack(
                pool=new_pool,
                used_frames=new_used,
                group_pairs=new_groups,
                assignment=new_assignment,
                retained=child_retained,
                feasibility_only=feasibility_only,
                ignore_set_conflicts=ignore_set_conflicts,
            )
            if feasibility_only and self.best_assignment is not None:
                return
            if not feasibility_only and self.best_score == upper:
                return


_DEGRADED_MOVE = _Move(frame_ids=(), pairs=frozenset(), retained=False)
_DEGRADED_RECORD = _Move(frame_ids=(), pairs=frozenset(), retained=False)


# ---------------------------------------------------------------------------
# Trust map and infeasibility analysis
# ---------------------------------------------------------------------------
def _build_trust_map(config: PlannerConfig) -> dict[str, frozenset[str]]:
    trust: dict[str, set[str]] = {
        req.group_id: {req.group_id} for req in config.requests
    }
    for policy in config.image_policies:
        members = set(policy.groups)
        for group in policy.groups:
            trust.setdefault(group, {group}).update(members)
    return {g: frozenset(s) for g, s in trust.items()}


def _feasible(
    config: PlannerConfig,
    units: list[_Unit],
    trust_map,
    ignore_set_conflicts: bool = False,
) -> bool:
    search = _Search(config, units, trust_map)
    return search.run(feasibility_only=True,
                      ignore_set_conflicts=ignore_set_conflicts)


def _filter_units(units: list[_Unit], request_ids: frozenset[str]) -> list[_Unit]:
    out = []
    for unit in units:
        if unit.request_id not in request_ids:
            continue
        clone = _Unit(
            unit_id=unit.unit_id,
            request_id=unit.request_id,
            group_id=unit.group_id,
            image=unit.image,
            is_huge_parent=unit.is_huge_parent,
            moves=list(unit.moves),
            children=[c for c in unit.children if c.request_id in request_ids],
            child_ids=unit.child_ids,
        )
        out.append(clone)
    return out


def _conflict_core(
    config: PlannerConfig,
    units: list[_Unit],
    trust_map,
) -> ConflictCore:
    all_ids = [req.request_id for req in config.requests]
    subset = list(all_ids)
    # Inclusion-minimal infeasible subset: drop any request whose removal
    # still leaves an infeasible problem.
    for req_id in all_ids:
        trial = frozenset(r for r in subset if r != req_id)
        if not trial:
            continue
        if not _feasible(config, _filter_units(units, trial), trust_map):
            subset = list(trial)

    # Re-verify minimality independently: subset infeasible, every removal
    # feasible.
    subset_fs = frozenset(subset)
    core_infeasible = not _feasible(
        config, _filter_units(units, subset_fs), trust_map)
    removals_feasible = all(
        _feasible(
            config,
            _filter_units(units, frozenset(r for r in subset if r != req_id)),
            trust_map,
        )
        for req_id in subset
    )
    minimal_verified = core_infeasible and removals_feasible

    relaxed_feasible = _feasible(
        config,
        _filter_units(units, subset_fs),
        trust_map,
        ignore_set_conflicts=True,
    )
    if relaxed_feasible:
        reason = "set_conflict"
        detail = (
            "distrusting groups cannot be placed on disjoint LLC (slice, set) "
            "pairs; relaxing the set-isolation rule makes the subset feasible"
        )
    else:
        reason = "frame_capacity"
        detail = (
            "no eligible frame / aligned huge-page window covers the requests "
            "even when LLC set isolation is relaxed"
        )

    exclusive = _exclusive_pairs(config, units, subset_fs, trust_map)
    return ConflictCore(
        request_ids=tuple(subset),
        reason=reason,
        detail=detail,
        exclusive_pairs=exclusive,
        minimal_verified=minimal_verified,
    )


def _exclusive_pairs(
    config: PlannerConfig,
    units: list[_Unit],
    subset: frozenset[str],
    trust_map,
) -> tuple[tuple[str, str], ...]:
    """Request pairs (distrusting) whose every option overlaps on LLC sets."""
    req_by_id = {req.request_id: req for req in config.requests}
    unit_by_req = {u.request_id: u for u in units if u.request_id in subset}
    pairs_out: list[tuple[str, str]] = []
    for id_a, id_b in combinations(sorted(subset), 2):
        req_a, req_b = req_by_id[id_a], req_by_id[id_b]
        if req_b.group_id in trust_map.get(req_a.group_id, frozenset()):
            continue
        ua, ub = unit_by_req[id_a], unit_by_req[id_b]
        # Universe of moves each request can take (retained windows plus every
        # single eligible frame, covering degraded placements).
        choices_a = _choice_universe(ua)
        choices_b = _choice_universe(ub)
        disjoint_exists = any(
            not (ma.pairs & mb.pairs) for ma in choices_a for mb in choices_b
        )
        if not disjoint_exists:
            pairs_out.append((id_a, id_b))
    return tuple(pairs_out)


def _choice_universe(unit: _Unit) -> list[_Move]:
    """All footprint-level choices a request can take.

    Retained huge windows plus every single eligible frame (the latter covers
    every degraded placement: degradation assigns one distinct frame per
    child, and the parent's reachable pairs are the union of the frames it may
    draw from).
    """
    if not unit.is_huge_parent:
        return list(unit.moves)
    universe = list(unit.moves)
    seen_frames: set[str] = set()
    for child in unit.children:
        for move in child.moves:
            fid = move.frame_ids[0]
            if fid not in seen_frames:
                seen_frames.add(fid)
                universe.append(move)
    if not unit.children:
        # Fixed huge request: only its retained window(s) exist.
        pass
    return universe


# ---------------------------------------------------------------------------
# Report construction
# ---------------------------------------------------------------------------
def _build_report(
    config: PlannerConfig,
    units: list[_Unit],
    assignment: dict[str, _Move],
    conflict: Optional[ConflictCore],
) -> PlacementReport:
    topo = config.topology
    info_by_id = {}
    for f in config.frames:
        fp = topo.footprint(f.base, f.size)
        info_by_id[f.frame_id] = _FrameInfo(f, fp, fp.pairs())
    huge_total = sum(1 for r in config.requests if r.page_type == PAGE_HUGE)

    if assignment is None:
        return PlacementReport(
            feasible=False,
            reason="no placement satisfies frame eligibility and LLC isolation",
            placements=(),
            group_sets={},
            intersections=(),
            retained_huge_pages=0,
            total_huge_requests=huge_total,
            conflict=conflict,
            candidate_frames=len(config.frames),
        )

    placements: list[RequestPlacement] = []
    group_pairs: dict[str, set[tuple[int, int]]] = {}
    # group -> frame id -> owning request id, for witness materialisation
    group_frames: dict[str, list[tuple[str, str]]] = {}
    retained_count = 0

    for req in config.requests:
        parent = next(u for u in units if u.request_id == req.request_id
                      and u.unit_id == req.request_id)
        if parent.is_huge_parent and assignment[req.request_id] is _DEGRADED_RECORD:
            frame_ids = tuple(
                assignment[child.unit_id].frame_ids[0]
                for child in parent.children
            )
            retained, degraded = False, True
        else:
            move = assignment[req.request_id]
            frame_ids = move.frame_ids
            retained = bool(move.retained)
            degraded = req.page_type == PAGE_HUGE and not retained
        if retained:
            retained_count += 1
        pairs: set[tuple[int, int]] = set()
        for fid in frame_ids:
            pairs |= info_by_id[fid].pairs
        group_pairs.setdefault(req.group_id, set()).update(pairs)
        group_frames.setdefault(req.group_id, []).extend(
            (fid, req.request_id) for fid in frame_ids
        )
        placements.append(
            RequestPlacement(
                request_id=req.request_id,
                group_id=req.group_id,
                frame_ids=frame_ids,
                frame_bases=tuple(info_by_id[fid].frame.base for fid in frame_ids),
                image=req.image,
                retained_huge=retained,
                degraded_huge=degraded,
                footprint_pairs=tuple(sorted(pairs)),
            )
        )

    group_sets = {
        group: {
            slice_id: tuple(sorted({s for (sl, s) in pairs if sl == slice_id}))
            for slice_id in {sl for (sl, _) in pairs}
        }
        for group, pairs in group_pairs.items()
    }

    intersections = _build_intersections(topo, group_pairs, group_frames, info_by_id)

    return PlacementReport(
        feasible=True,
        reason=None,
        placements=tuple(placements),
        group_sets=group_sets,
        intersections=tuple(intersections),
        retained_huge_pages=retained_count,
        total_huge_requests=huge_total,
        conflict=None,
        candidate_frames=len(config.frames),
    )


def _build_intersections(topo, group_pairs, group_frames, info_by_id):
    intersections: list[GroupIntersection] = []
    groups = sorted(group_pairs)
    for ga, gb in combinations(groups, 2):
        shared = group_pairs[ga] & group_pairs[gb]
        if not shared:
            continue
        witnesses: list[WitnessPair] = []
        for slice_id, set_id in sorted(shared):
            addr_a, req_a = _first_group_line(
                topo, group_frames[ga], info_by_id, slice_id, set_id)
            addr_b, req_b = _first_group_line(
                topo, group_frames[gb], info_by_id, slice_id, set_id)
            witnesses.append(
                WitnessPair(
                    group_a=ga, group_b=gb,
                    slice_id=slice_id, set_id=set_id,
                    address_a=addr_a, address_b=addr_b,
                    request_a=req_a, request_b=req_b,
                )
            )
        intersections.append(
            GroupIntersection(
                group_a=ga, group_b=gb,
                shared_sets=tuple(sorted(shared)),
                witnesses=tuple(witnesses),
            )
        )
    return intersections


def _first_group_line(topo, owned_frames, info_by_id, slice_id, set_id):
    for fid, req_id in owned_frames:
        frame = info_by_id[fid].frame
        if (slice_id, set_id) not in info_by_id[fid].pairs:
            continue
        address = topo._first_line_for(frame.base, frame.size, slice_id, set_id)
        return address, req_id
    raise RuntimeError("internal error: witness frame missing")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def solve(config: PlannerConfig) -> PlacementReport:
    """Find the optimal placement for ``config`` and return a full report."""
    _validate(config)
    trust_map = _build_trust_map(config)
    units = _build_units(config)

    search = _Search(config, units, trust_map)
    search.run(feasibility_only=False, ignore_set_conflicts=False)
    if search.best_assignment is not None:
        return _build_report(config, units, search.best_assignment, None)

    conflict = _conflict_core(config, units, trust_map)
    return _build_report(config, units, None, conflict)
