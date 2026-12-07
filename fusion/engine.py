"""Fusion engine: versioned trees, per-version model specs, request fusion.

Every request pins a model/tree version.  The engine keeps all registered
versions side by side and resolves node ids strictly inside the request's own
version, so an old request that arrives *after* a version change still fuses
against the old tree -- new categories that reuse the same numeric ids are
never applied to old results.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from . import solver
from .tree import ClassTree


class FusionError(Exception):
    """Base class of all fusion-engine errors."""


class UnknownVersionError(FusionError):
    pass


class UnknownModelError(FusionError):
    pass


class UnknownOutputLabelError(FusionError):
    pass


class DuplicateRegistrationError(FusionError):
    pass


@dataclass(frozen=True)
class ModelSpec:
    """How one model's raw outputs map onto one tree version.

    ``output_map`` maps the model's own output label (its class index or
    name, in whatever order the model emits) to a node id of the tree
    registered under ``version``.  The mapped node may be a leaf *or* an
    internal (parent) class.  Outputs absent from the map -- and classes a
    model never reports -- are treated as missing, never as zero.
    """

    model_id: str
    version: str
    weight: float
    output_map: Mapping[str, str]


@dataclass(frozen=True)
class ModelObservation:
    """One model's reported probabilities for a single request."""

    model_id: str
    probabilities: Mapping[str, float]  # output label -> probability


@dataclass(frozen=True)
class FusionRequest:
    """A fusion request pinned to one version."""

    request_id: str
    version: str
    observations: tuple[ModelObservation, ...]


@dataclass(frozen=True)
class LeafRange:
    """Achievable interval of one leaf probability over the optimal set."""

    low: float
    high: float


@dataclass(frozen=True)
class FusionResult:
    request_id: str
    version: str
    leaf_ids: tuple[str, ...]
    distribution: Mapping[str, float]  # one optimal point
    ranges: Mapping[str, LeafRange]    # optimal-set range per leaf
    unique: bool                       # True iff the optimum is a single point


class FusionEngine:
    """Registry of versioned trees/models plus the fusion entry points."""

    UNIQUE_TOL = 1e-7

    def __init__(self) -> None:
        self._trees: dict[str, ClassTree] = {}
        self._models: dict[tuple[str, str], ModelSpec] = {}

    # -- registration ------------------------------------------------------

    def register_tree(self, tree: ClassTree) -> None:
        if tree.version in self._trees:
            raise DuplicateRegistrationError(f"tree version {tree.version!r} already registered")
        self._trees[tree.version] = tree

    def register_model(self, spec: ModelSpec) -> None:
        tree = self._trees.get(spec.version)
        if tree is None:
            raise UnknownVersionError(f"no tree registered for version {spec.version!r}")
        if not (spec.weight > 0.0):
            raise ValueError("model weight must be positive")
        key = (spec.version, spec.model_id)
        if key in self._models:
            raise DuplicateRegistrationError(
                f"model {spec.model_id!r} already registered for version {spec.version!r}"
            )
        for label, node_id in spec.output_map.items():
            if node_id not in tree:
                raise FusionError(
                    f"output label {label!r} maps to unknown node {node_id!r} "
                    f"in version {spec.version!r}"
                )
        self._models[key] = spec

    # -- fusion ------------------------------------------------------------

    def fuse(self, request: FusionRequest) -> FusionResult:
        tree = self._trees.get(request.version)
        if tree is None:
            raise UnknownVersionError(f"no tree registered for version {request.version!r}")
        leaves = tree.leaves
        index = {lid: i for i, lid in enumerate(leaves)}
        n = len(leaves)

        rows: list[list[float]] = []
        targets: list[float] = []
        weights: list[float] = []
        for obs in request.observations:
            spec = self._models.get((request.version, obs.model_id))
            if spec is None:
                raise UnknownModelError(
                    f"model {obs.model_id!r} not registered for version {request.version!r}"
                )
            for label, prob in obs.probabilities.items():
                if label not in spec.output_map:
                    raise UnknownOutputLabelError(
                        f"model {obs.model_id!r} has no output label {label!r}"
                    )
                if not (0.0 <= prob <= 1.0):
                    raise ValueError(f"probability out of [0, 1]: {prob!r}")
                node_id = spec.output_map[label]
                row = [0.0] * n
                for lid in tree.subtree_leaves(node_id):
                    row[index[lid]] = 1.0
                rows.append(row)
                targets.append(float(prob))
                weights.append(spec.weight)

        x_star = solver.solve(rows, targets, weights, n)
        bounds = solver.ranges(rows, targets, weights, x_star, n)
        leaf_ranges = {
            lid: LeafRange(low=bounds[i][0], high=bounds[i][1]) for i, lid in enumerate(leaves)
        }
        unique = all(r.high - r.low <= self.UNIQUE_TOL for r in leaf_ranges.values())
        return FusionResult(
            request_id=request.request_id,
            version=request.version,
            leaf_ids=leaves,
            distribution={lid: x_star[i] for i, lid in enumerate(leaves)},
            ranges=leaf_ranges,
            unique=unique,
        )

    def fuse_batch(self, requests: Iterable[FusionRequest]) -> dict[str, FusionResult]:
        """Fuse a batch of requests, each against its own pinned version.

        Requests may interleave versions arbitrarily (e.g. an old request
        arriving after a version change); every request is resolved against
        the tree and model specs of *its* version only.
        """
        results: dict[str, FusionResult] = {}
        for req in requests:
            if req.request_id in results:
                raise ValueError(f"duplicate request_id {req.request_id!r} in batch")
            results[req.request_id] = self.fuse(req)
        return results
