"""Core domain model for the archive block-read planner.

Media geometry
--------------
The archive has two stacked media layers. Each layer owns a contiguous run of
physical tracks made of two parts:

* ``tracks_per_layer`` **logical** tracks, addressable by block numbers;
* ``spare_tracks_per_layer`` **spare** tracks, outside the addressable range,
  used as replacement area for bad zones.

The layer's run is ``stride = tracks_per_layer + spare_tracks_per_layer``
tracks wide and is numbered ``layer * stride .. (layer+1) * stride - 1``.
Sector ``s`` of physical track ``t`` of layer ``L`` therefore has physical
track ``L*stride + t``; the same logical track number on both layers is
radially aligned under the head.

Logical layout
--------------
Blocks are numbered globally ``0 .. 2*tracks_per_layer*tabs_per_track - 1``.
Each layer's logical tracks are split into bands of ``zone_width`` tracks, so
canonical band ``b`` covers the blocks of ``zone_width`` tracks starting at
that band's home track. A :class:`Remap` relocates one band's extent into the
spare area; the extent must stay inside a single layer and must not overlap
another band's home extent or another remap (a relocated bad zone cannot
overwrite live data).

Sharing
-------
Blocks are physical sectors: reading a block once satisfies every request that
names it.

Direction
---------
``DriveGeometry.layer_direction[L]`` describes how the head behaves when it
*enters* layer ``L``. ``same_direction`` preserves radial phase, so the seek
starts from the optically aligned track; ``opposite_direction`` re-enters at
that layer's band edge. Which mode a real spiral uses is supplied by the
caller; this module assumes neither.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Sequence, Tuple

SAME_DIRECTION = "same_direction"
OPPOSITE_DIRECTION = "opposite_direction"
DIRECTION_MODES = (SAME_DIRECTION, OPPOSITE_DIRECTION)

DEFAULT_TRACK_SEEK_COST = 1
DEFAULT_LAYER_SWITCH_COST = 4


class PlanError(ValueError):
    """Base class for every validation error raised by this library."""


class GeometryError(PlanError):
    """The supplied geometry or layout is not self-consistent."""


class RequirementError(PlanError):
    """The supplied read requests violate the planner contract."""


def _positive_int(value: object, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise GeometryError("%s must be a positive int" % name)
    return value


@dataclass(frozen=True)
class DriveGeometry:
    tabs_per_track: int
    tracks_per_layer: int
    spare_tracks_per_layer: int = 0
    layers: int = 2
    layer_direction: Tuple[str, ...] = (SAME_DIRECTION, OPPOSITE_DIRECTION)
    track_seek_cost: int = DEFAULT_TRACK_SEEK_COST
    layer_switch_cost: int = DEFAULT_LAYER_SWITCH_COST

    def __post_init__(self) -> None:
        if self.layers != 2:
            raise GeometryError("exactly two layers are supported")
        _positive_int(self.tabs_per_track, "tabs_per_track")
        _positive_int(self.tracks_per_layer, "tracks_per_layer")
        if (
            not isinstance(self.spare_tracks_per_layer, int)
            or isinstance(self.spare_tracks_per_layer, bool)
            or self.spare_tracks_per_layer < 0
        ):
            raise GeometryError("spare_tracks_per_layer must be a non-negative int")
        if not isinstance(self.layer_direction, tuple) or len(self.layer_direction) != self.layers:
            raise GeometryError("layer_direction must be a tuple naming both layers")
        for mode in self.layer_direction:
            if mode not in DIRECTION_MODES:
                raise GeometryError("invalid direction mode %r" % (mode,))
        for name in ("track_seek_cost", "layer_switch_cost"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise GeometryError("%s must be a non-negative int" % name)

    # -- derived -----------------------------------------------------------
    @property
    def stride(self) -> int:
        """Physical tracks occupied by one layer, logical plus spare."""
        return self.tracks_per_layer + self.spare_tracks_per_layer

    @property
    def total_tracks(self) -> int:
        return self.layers * self.stride

    @property
    def total_blocks(self) -> int:
        return self.layers * self.tracks_per_layer * self.tabs_per_track

    def band_start(self, layer: int) -> int:
        """First physical track of a layer's run."""
        if not isinstance(layer, int) or isinstance(layer, bool) or layer not in (0, 1):
            raise GeometryError("layer must be 0 or 1, got %r" % (layer,))
        return layer * self.stride

    def logical_start(self, layer: int) -> int:
        return layer * self.stride

    def logical_end(self, layer: int) -> int:
        return layer * self.stride + self.tracks_per_layer

    def spare_start(self, layer: int) -> int:
        return self.logical_end(layer)

    def spare_end(self, layer: int) -> int:
        return (layer + 1) * self.stride

    def layer_of_track(self, track: int) -> int:
        if not isinstance(track, int) or isinstance(track, bool):
            raise GeometryError("physical track must be an int")
        if track < 0 or track >= self.total_tracks:
            raise GeometryError(
                "physical track %r outside 0..%d" % (track, self.total_tracks - 1)
            )
        return track // self.stride

    def layer_of_block(self, block_id: int) -> int:
        per_layer = self.tracks_per_layer * self.tabs_per_track
        if not isinstance(block_id, int) or isinstance(block_id, bool):
            raise GeometryError("block id must be an int")
        if block_id < 0 or block_id >= self.total_blocks:
            raise GeometryError(
                "block %r outside media 0..%d" % (block_id, self.total_blocks - 1)
            )
        return block_id // per_layer


@dataclass(frozen=True)
class Remap:
    """Replacement placement of one canonical band, in a layer's spare area."""

    band: int
    physical_start: int
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.band, int) or isinstance(self.band, bool) or self.band < 0:
            raise GeometryError("remap band must be a non-negative int")
        if (
            not isinstance(self.physical_start, int)
            or isinstance(self.physical_start, bool)
            or self.physical_start < 0
        ):
            raise GeometryError("remap physical_start must be a non-negative int")
        if not isinstance(self.note, str):
            raise GeometryError("remap note must be a string")


@dataclass(frozen=True)
class DriveMap:
    geometry: DriveGeometry
    zone_width: int
    remaps: Mapping[int, Remap] = field(default_factory=dict)

    def __post_init__(self) -> None:
        geo = self.geometry
        if not isinstance(self.zone_width, int) or isinstance(self.zone_width, bool):
            raise GeometryError("zone_width must be an int")
        if self.zone_width < 1:
            raise GeometryError("zone_width must be a positive int")
        if geo.tracks_per_layer % self.zone_width != 0:
            raise GeometryError("tracks_per_layer must be divisible by zone_width")

        normalized: Dict[int, Remap] = {}
        for key, remap in dict(self.remaps).items():
            if not isinstance(remap, Remap):
                raise GeometryError("remaps values must be Remap instances")
            if key != remap.band:
                raise GeometryError(
                    "remap key %r disagrees with Remap.band %r" % (key, remap.band)
                )
            if remap.band >= self.bands:
                raise GeometryError(
                    "remap band %d outside 0..%d" % (remap.band, self.bands - 1)
                )
            normalized[remap.band] = remap
        object.__setattr__(self, "remaps", normalized)

        for band, remap in sorted(normalized.items()):
            self._check_remap_extent(remap)
        self._check_disjoint()

    # -- validation ---------------------------------------------------------
    def _extent(self, band: int) -> Tuple[int, int]:
        start = self.remaps[band].physical_start if band in self.remaps else self.home_start(band)
        return start, start + self.zone_width

    def _check_remap_extent(self, remap: Remap) -> None:
        geo = self.geometry
        start = remap.physical_start
        end = start + self.zone_width  # exclusive
        if end > geo.total_tracks:
            raise GeometryError(
                "remap for band %d leaves the media (tracks %d..%d)"
                % (remap.band, start, end - 1)
            )
        if geo.layer_of_track(start) != geo.layer_of_track(end - 1):
            raise GeometryError(
                "remap for band %d straddles the layer gap (tracks %d..%d)"
                % (remap.band, start, end - 1)
            )

    def _check_disjoint(self) -> None:
        owner: Dict[int, str] = {}
        # Home (canonical) extents of every band first.
        for band in range(self.bands):
            if band in self.remaps:
                continue
            start = self.home_start(band)
            for track in range(start, start + self.zone_width):
                owner[track] = "band %d (home)" % band
        # Then remapped extents, which must not shadow anything live.
        for band in sorted(self.remaps):
            start = self.remaps[band].physical_start
            for track in range(start, start + self.zone_width):
                if track in owner:
                    raise GeometryError(
                        "remap for band %d overlaps %s at physical track %d"
                        % (band, owner[track], track)
                    )
                owner[track] = "band %d (remap)" % band

    # -- layout -------------------------------------------------------------
    @property
    def bands(self) -> int:
        return self.geometry.layers * (
            self.geometry.tracks_per_layer // self.zone_width
        )

    def band_of_block(self, block_id: int) -> int:
        """Canonical band id; blocks are numbered per layer."""
        self._check_block(block_id)
        per_layer_band = self.geometry.tracks_per_layer // self.zone_width
        per_layer_blocks = self.geometry.tracks_per_layer * self.geometry.tabs_per_track
        layer = block_id // per_layer_blocks
        within = block_id % per_layer_blocks
        return layer * per_layer_band + within // self.blocks_per_band

    @property
    def blocks_per_band(self) -> int:
        return self.zone_width * self.geometry.tabs_per_track

    def home_layer(self, band: int) -> int:
        self._check_band(band)
        per_layer = self.geometry.tracks_per_layer // self.zone_width
        return band // per_layer

    def home_start(self, band: int) -> int:
        """Canonical physical start track of a band (ignoring remaps)."""
        layer = self.home_layer(band)
        per_layer = self.geometry.tracks_per_layer // self.zone_width
        index_in_layer = band % per_layer
        return self.geometry.logical_start(layer) + index_in_layer * self.zone_width

    def band_physical_start(self, band: int) -> int:
        self._check_band(band)
        remap = self.remaps.get(band)
        if remap is not None:
            return remap.physical_start
        return self.home_start(band)

    def is_remapped(self, band: int) -> bool:
        return band in self.remaps

    def _check_band(self, band: int) -> None:
        if not isinstance(band, int) or isinstance(band, bool) or band < 0:
            raise GeometryError("band must be a non-negative int")
        if band >= self.bands:
            raise GeometryError("band %r outside 0..%d" % (band, self.bands - 1))

    def _check_block(self, block_id: int) -> None:
        if (
            not isinstance(block_id, int)
            or isinstance(block_id, bool)
            or block_id < 0
            or block_id >= self.geometry.total_blocks
        ):
            raise GeometryError(
                "block %r outside media 0..%d" % (block_id, self.geometry.total_blocks - 1)
            )

    def band_of_block(self, block_id: int) -> int:
        """Canonical band id; blocks are numbered per layer."""
        self._check_block(block_id)
        per_layer_band = self.geometry.tracks_per_layer // self.zone_width
        per_layer_blocks = self.geometry.tracks_per_layer * self.geometry.tabs_per_track
        layer = block_id // per_layer_blocks
        within = block_id % per_layer_blocks
        return layer * per_layer_band + within // self.blocks_per_band

    def resolve_block(self, block_id: int) -> Tuple[int, int]:
        """Map a logical block to ``(physical_track, physical_sector)``."""
        self._check_block(block_id)
        tabs = self.geometry.tabs_per_track
        band = self.band_of_block(block_id)
        per_layer_blocks = self.geometry.tracks_per_layer * tabs
        offset = block_id % per_layer_blocks % self.blocks_per_band
        track = self.band_physical_start(band) + offset // tabs
        sector = offset % tabs
        return track, sector

    def resolve_blocks(self, block_ids: Iterable[int]) -> Tuple[Tuple[int, int], ...]:
        return tuple(self.resolve_block(b) for b in block_ids)

    def layer_of_block(self, block_id: int) -> int:
        track, _ = self.resolve_block(block_id)
        return self.geometry.layer_of_track(track)

    def layout_issues(self) -> Tuple[str, ...]:
        """Re-scan the physical extents and report any double booking.

        The constructor rejects overlaps on the remap path, so a valid map
        returns ``()``. The scan exists so a caller (or a test) can detect a
        map whose internal state was mutated after construction.
        """
        owner: Dict[int, str] = {}
        issues: List[str] = []
        for band in range(self.bands):
            start = self.band_physical_start(band)
            for track in range(start, start + self.zone_width):
                if track in owner:
                    issues.append(
                        "physical track %d claimed by %s and band %d"
                        % (track, owner[track], band)
                    )
                else:
                    owner[track] = "band %d" % band
        return tuple(issues)


@dataclass(frozen=True)
class ReadRequest:
    request_id: str
    blocks: Tuple[int, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not self.request_id:
            raise RequirementError("request_id must be a non-empty string")
        if not isinstance(self.blocks, tuple):
            raise RequirementError("blocks must be a tuple of ints")
        if not self.blocks:
            raise RequirementError("request %r reads no blocks" % self.request_id)
        for block in self.blocks:
            if not isinstance(block, int) or isinstance(block, bool):
                raise RequirementError("block ids must be ints, got %r" % (block,))
        if len(set(self.blocks)) != len(self.blocks):
            raise RequirementError("request %r repeats a block" % self.request_id)

    @property
    def block_count(self) -> int:
        return len(self.blocks)


def make_request(request_id: str, blocks: Sequence[int]) -> ReadRequest:
    return ReadRequest(request_id=request_id, blocks=tuple(blocks))


def validate_requests(
    requests: Sequence[ReadRequest], geometry: DriveGeometry
) -> Dict[str, ReadRequest]:
    by_id: Dict[str, ReadRequest] = {}
    for request in requests:
        if not isinstance(request, ReadRequest):
            raise RequirementError("requests must be ReadRequest instances")
        if request.request_id in by_id:
            raise RequirementError("duplicate request id %r" % request.request_id)
        by_id[request.request_id] = request
        for block in request.blocks:
            if block < 0 or block >= geometry.total_blocks:
                raise RequirementError(
                    "request %r reads block %d outside media 0..%d"
                    % (request.request_id, block, geometry.total_blocks - 1)
                )
    return by_id


def required_blocks(requests: Sequence[ReadRequest]) -> Tuple[int, ...]:
    """Sorted distinct blocks the union of the requests needs."""
    blocks = set()
    for request in requests:
        blocks.update(request.blocks)
    return tuple(sorted(blocks))


def candidate_tracks(blocks: Iterable[int], drive_map: DriveMap) -> Tuple[int, ...]:
    """Sorted distinct physical tracks covering ``blocks``."""
    return tuple(sorted({drive_map.resolve_block(b)[0] for b in blocks}))
