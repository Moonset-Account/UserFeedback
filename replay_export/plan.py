"""Expression plan data structures and deterministic tree ordering."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from .codec import CoordinateCodec
from .model import Cell, VersionTree

MODE_DELTA = "delta"
MODE_KEYFRAME = "keyframe"
MODE_INHERIT = "inherit"
MODE_ROOT = "root"


@dataclass(frozen=True)
class CoordinateUnit:
    """One coordinate sequence selected for a particular encoding location."""

    key: str
    location: str  # brush | erase_target | keyframe_layer
    version_id: str
    stroke_id: str  # source id; archive rendering applies renumbering
    cells: tuple[Cell, ...]
    codec: CoordinateCodec
    bytes: int


@dataclass(frozen=True)
class BlockPlan:
    block_id: str
    node_ids: tuple[str, ...]


@dataclass(frozen=True)
class ExpressionPlan:
    """A complete minimum-cost candidate expression.

    ``modes`` contains every non-root version.  Delta nodes are packaged into
    ``blocks``; keyframe nodes have layer units in ``units``.
    """

    modes: Mapping[str, str]
    blocks: tuple[BlockPlan, ...]
    units: tuple[CoordinateUnit, ...]
    renumber: bool
    total_bytes: int
    breakdown: Mapping[str, int] = field(default_factory=dict)

    def units_for_node(self, version_id: str) -> tuple[CoordinateUnit, ...]:
        return tuple(unit for unit in self.units if unit.version_id == version_id)

    def coordinate_unit(self, key: str) -> CoordinateUnit:
        for unit in self.units:
            if unit.key == key:
                return unit
        raise KeyError(key)


@dataclass(frozen=True)
class OptimizationResult:
    plan: ExpressionPlan
    best_bytes: int
    candidates_evaluated: int
    max_versions: int
    baseline_bytes: int
    cost_table_prices: Mapping[str, int]
