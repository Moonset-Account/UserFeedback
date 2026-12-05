"""Retirement planning for XOR-generated strip archives (GF(2)).

The module is intentionally standard-library only.  A binary coefficient matrix
is interpreted with one matrix row per strip and one matrix column per original
record column::

    strip_value[s] = XOR_c A[s][c] * raw_record[c]

A linear query ``q`` is itself a binary vector over original columns.  It can be
evaluated from a retained set of strips exactly when ``q`` belongs to the GF(2)
row span of the retained matrix.  The target column is unreconstructible exactly
when the target unit vector is outside that row span.

Devices own disjoint groups of strip rows.  Destroying a device removes all of
its local strips, while rows listed in ``permanent_strips`` remain available
because copies were already sent to partners.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

__version__ = "1.0.0"

__all__ = [
    "Counterexample",
    "DeviceSpec",
    "NoFeasiblePlan",
    "QueryReconstruction",
    "QuerySpec",
    "RetirementPlan",
    "RetirementRequest",
    "RetirementPlanningError",
    "InvalidRetirementInput",
    "GF2Basis",
    "plan_retirement",
    "plan_retirement_from_dict",
    "request_from_dict",
    "solve_row_combination",
    "find_target_witness",
    "main",
]


class RetirementPlanningError(Exception):
    """Base class for retirement-planning failures."""


class InvalidRetirementInput(RetirementPlanningError, ValueError):
    """The supplied matrix, devices, queries, or target is invalid."""


class NoFeasiblePlan(RetirementPlanningError):
    """No whole-device destruction set satisfies all constraints."""


# Descriptive alias used by the internal search paths.
NoFeasiblePlanError = NoFeasiblePlan


# ---------------------------------------------------------------------------
# GF(2) primitives
# ---------------------------------------------------------------------------


def _coerce_binary_vector(value: Any, length: int | None, name: str) -> tuple[int, ...]:
    """Coerce a sequence of 0/1 values, or an integer bit mask, to a tuple."""
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0:
            raise InvalidRetirementInput(f"{name}: bit mask must be non-negative")
        if length is not None and value >= (1 << length):
            raise InvalidRetirementInput(f"{name}: bit mask has more than {length} bits")
        width = length if length is not None else value.bit_length()
        return tuple((value >> i) & 1 for i in range(width))

    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise InvalidRetirementInput(f"{name}: expected a sequence of 0/1 values")

    bits: list[int] = []
    for index, item in enumerate(value):
        if isinstance(item, bool):
            bit = int(item)
        elif isinstance(item, int):
            if item not in (0, 1):
                raise InvalidRetirementInput(f"{name}[{index}] must be 0 or 1")
            bit = item
        else:
            raise InvalidRetirementInput(f"{name}[{index}] must be an integer 0 or 1")
        bits.append(bit)

    if length is not None and len(bits) != length:
        raise InvalidRetirementInput(
            f"{name}: expected {length} entries, got {len(bits)}"
        )
    return tuple(bits)


def vector_to_mask(vector: Sequence[int]) -> int:
    """Convert a 0/1 column vector to an integer bit mask."""
    mask = 0
    for index, bit in enumerate(vector):
        if bit:
            mask |= 1 << index
    return mask


def mask_to_vector(mask: int, length: int) -> tuple[int, ...]:
    return tuple((mask >> index) & 1 for index in range(length))


def gf2_dot(left: int, right: int) -> int:
    """Dot product over GF(2), returned as 0 or 1."""
    return (left & right).bit_count() & 1


class GF2Basis:
    """A small row-echelon basis for binary vectors represented as int masks."""

    __slots__ = ("pivots",)

    def __init__(self, rows: Sequence[int] = ()) -> None:
        # pivot bit -> echelon vector whose highest set bit is that pivot
        self.pivots: dict[int, int] = {}
        for row in rows:
            self.add(row)

    def add(self, row: int) -> bool:
        """Add a vector. Return True if it enlarged the basis."""
        vector = row
        while vector:
            pivot = vector.bit_length() - 1
            basis_vector = self.pivots.get(pivot)
            if basis_vector is None:
                self.pivots[pivot] = vector
                return True
            vector ^= basis_vector
        return False

    def contains(self, vector: int) -> bool:
        """Return whether ``vector`` is in the span of the inserted rows."""
        current = vector
        while current:
            pivot = current.bit_length() - 1
            basis_vector = self.pivots.get(pivot)
            if basis_vector is None:
                return False
            current ^= basis_vector
        return True

    def rank(self) -> int:
        return len(self.pivots)

    def copy(self) -> "GF2Basis":
        clone = GF2Basis()
        clone.pivots = self.pivots.copy()
        return clone


def solve_row_combination(rows: Sequence[int], target: int) -> list[int] | None:
    """Find coefficients ``c`` such that ``xor(c[i] * rows[i]) == target``.

    Coefficients are returned in the same order as ``rows`` and contain only
    0/1 values.  Return ``None`` when ``target`` is not in the row span.
    """
    # pivot -> (basis vector, provenance mask over original row indices)
    basis: dict[int, tuple[int, int]] = {}

    for row_index, row in enumerate(rows):
        vector = row
        combination = 1 << row_index
        while vector:
            pivot = vector.bit_length() - 1
            existing = basis.get(pivot)
            if existing is None:
                basis[pivot] = (vector, combination)
                break
            basis_vector, basis_combination = existing
            vector ^= basis_vector
            combination ^= basis_combination

    target_vector = target
    coefficient_mask = 0
    while target_vector:
        pivot = target_vector.bit_length() - 1
        existing = basis.get(pivot)
        if existing is None:
            return None
        basis_vector, basis_combination = existing
        target_vector ^= basis_vector
        coefficient_mask ^= basis_combination

    return [(coefficient_mask >> row_index) & 1 for row_index in range(len(rows))]


def find_target_witness(
    remaining_rows: Sequence[int],
    n_columns: int,
    target_column: int,
) -> int | None:
    """Find ``delta`` with ``A_R delta = 0`` and ``delta[target] = 1``.

    Such a delta is exactly the difference between two raw samples that produce
    identical retained strips but different target-column values.  Return None
    when the target column is reconstructible from the retained rows.
    """
    if not 0 <= target_column < n_columns:
        raise InvalidRetirementInput("target_column is outside the matrix width")

    # Homogeneous strip equations A_R delta = 0, plus forced delta[target]=1.
    equations: list[tuple[int, int]] = [(row, 0) for row in remaining_rows]
    equations.append((1 << target_column, 1))

    pivot_rows: dict[int, tuple[int, int]] = {}
    for coefficient_mask, rhs in equations:
        coefficients = coefficient_mask
        value = rhs
        while coefficients:
            pivot = coefficients.bit_length() - 1
            existing = pivot_rows.get(pivot)
            if existing is None:
                pivot_rows[pivot] = (coefficients, value)
                break
            pivot_coefficients, pivot_rhs = existing
            coefficients ^= pivot_coefficients
            value ^= pivot_rhs
        else:
            if value:
                # An equation 0 = 1: the forced target constraint is impossible.
                return None

    # Free variables are chosen as zero.  Pivot rows are ordered by their
    # highest variable, so ascending back-substitution assigns lower pivots first.
    witness = 0
    for pivot in sorted(pivot_rows):
        coefficients, rhs = pivot_rows[pivot]
        lower_coefficients = coefficients ^ (1 << pivot)
        pivot_value = rhs ^ gf2_dot(lower_coefficients, witness)
        if pivot_value:
            witness |= 1 << pivot

    if not ((witness >> target_column) & 1):
        return None
    return witness


# ---------------------------------------------------------------------------
# Public data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DeviceSpec:
    """A device that owns one indivisible group of matrix row indices."""

    id: str
    cost: int | float
    strips: tuple[int, ...]


@dataclass(frozen=True)
class QuerySpec:
    """A linear query represented by binary coefficients over raw columns."""

    id: str
    coefficients: tuple[int, ...]


@dataclass(frozen=True)
class RetirementRequest:
    """Complete input for a retirement plan."""

    matrix: tuple[tuple[int, ...], ...]
    devices: tuple[DeviceSpec, ...]
    queries: tuple[QuerySpec, ...]
    target_column: int
    permanent_strips: tuple[int, ...] = ()
    strip_ids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class QueryReconstruction:
    """Coefficients and verification for one retained linear query."""

    query_id: str
    coefficients: tuple[int, ...]
    coefficient_strip_indices: tuple[int, ...]
    coefficient_strip_ids: tuple[str, ...]
    expression: str
    vector_verified: bool
    sample_evaluation: dict[str, int | bool]


@dataclass(frozen=True)
class Counterexample:
    """Two synthetic raw records with equal retained strips and unequal target."""

    target_column: int
    sample_a: tuple[int, ...]
    sample_b: tuple[int, ...]
    target_value_a: int
    target_value_b: int
    difference_vector: tuple[int, ...]
    remaining_strip_indices: tuple[int, ...]
    remaining_strip_ids: tuple[str, ...]
    strip_values_a: tuple[int, ...]
    strip_values_b: tuple[int, ...]
    strips_identical: bool
    target_differs: bool


@dataclass(frozen=True)
class RetirementPlan:
    """An optimal whole-device destruction plan and its proof attachments."""

    status: str
    total_cost: int | float
    destroyed_devices: tuple[dict[str, Any], ...]
    destroyed_device_ids: tuple[str, ...]
    remaining_strip_indices: tuple[int, ...]
    remaining_strip_ids: tuple[str, ...]
    query_reconstructions: tuple[QueryReconstruction, ...]
    counterexample: Counterexample
    algorithm: str
    search_nodes: int
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)


# ---------------------------------------------------------------------------
# Dictionary / JSON input coercion
# ---------------------------------------------------------------------------


def _coerce_cost(value: Any) -> int | float:
    if isinstance(value, bool):
        raise InvalidRetirementInput("device cost must be a non-negative number")
    if isinstance(value, int):
        if value < 0:
            raise InvalidRetirementInput("device cost must be non-negative")
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or value < 0:
            raise InvalidRetirementInput("device cost must be a finite non-negative number")
        if value.is_integer():
            return int(value)
        return value
    raise InvalidRetirementInput("device cost must be a number")


def _coerce_strip_refs(
    value: Any,
    strip_count: int,
    strip_ids: Sequence[str] | None,
    *,
    name: str,
) -> tuple[int, ...]:
    if value is None:
        return ()
    if isinstance(value, int) and not isinstance(value, bool):
        references: Sequence[Any] = (value,)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        references = value
    else:
        raise InvalidRetirementInput(f"{name}: expected a strip index or list of indices")

    indices: list[int] = []
    for reference in references:
        index: int | None = None
        if isinstance(reference, bool):
            index = int(reference)
        elif isinstance(reference, int):
            index = reference
        elif isinstance(reference, str):
            if strip_ids is not None and reference in strip_ids:
                index = list(strip_ids).index(reference)
            elif reference.isdigit():
                index = int(reference)
        if index is None or not 0 <= index < strip_count:
            raise InvalidRetirementInput(f"{name}: unknown strip reference {reference!r}")
        indices.append(index)

    if len(set(indices)) != len(indices):
        raise InvalidRetirementInput(f"{name}: duplicate strip references are not allowed")
    return tuple(indices)


def request_from_dict(data: Mapping[str, Any]) -> RetirementRequest:
    """Build a :class:`RetirementRequest` from a JSON-friendly mapping.

    Accepted keys include ``matrix``/``coefficient_matrix``, ``devices`` or
    ``device_groups``, ``queries``/``linear_queries``, ``target_column``/
    ``target``, and ``permanent_strips``/``permanent_strip_indices``.
    """
    if not isinstance(data, Mapping):
        raise InvalidRetirementInput("request must be a JSON object")

    matrix_data = data.get("matrix", data.get("coefficient_matrix"))
    if matrix_data is None:
        raise InvalidRetirementInput("missing required 'matrix'")
    if not isinstance(matrix_data, Sequence) or isinstance(matrix_data, (str, bytes)):
        raise InvalidRetirementInput("'matrix' must be a list of binary rows")

    matrix = tuple(
        _coerce_binary_vector(row, None, f"matrix row {index}")
        for index, row in enumerate(matrix_data)
    )
    if not matrix:
        raise InvalidRetirementInput("'matrix' must contain at least one strip row")
    n_columns = len(matrix[0])
    if n_columns == 0:
        raise InvalidRetirementInput("matrix rows must contain at least one column")
    for index, row in enumerate(matrix):
        if len(row) != n_columns:
            raise InvalidRetirementInput(
                f"matrix row {index} has width {len(row)}, expected {n_columns}"
            )
    strip_count = len(matrix)

    strip_ids_data = data.get("strip_ids", data.get("strip_names"))
    strip_ids: tuple[str, ...] | None = None
    if strip_ids_data is not None:
        if not isinstance(strip_ids_data, Sequence) or isinstance(strip_ids_data, (str, bytes)):
            raise InvalidRetirementInput("'strip_ids' must be a list of strings")
        strip_ids = tuple(str(item) for item in strip_ids_data)
        if len(strip_ids) != strip_count:
            raise InvalidRetirementInput("'strip_ids' length must equal the number of rows")

    target_data = data.get("target_column", data.get("target"))
    if isinstance(target_data, bool) or not isinstance(target_data, int):
        raise InvalidRetirementInput("'target_column' must be an integer column index")
    target_column = target_data
    if not 0 <= target_column < n_columns:
        raise InvalidRetirementInput(
            f"target_column={target_column} is outside 0..{n_columns - 1}"
        )

    devices_data = data.get("devices", data.get("device_groups"))
    if devices_data is None:
        # Also accept the shape named directly by the task: separate cost and
        # strip-group mappings.
        costs_data = data.get("device_costs", data.get("costs"))
        groups_data = data.get(
            "device_strips", data.get("strip_groups", data.get("groups"))
        )
        if isinstance(costs_data, Mapping):
            devices_data = [
                {
                    "id": str(device_id),
                    "cost": cost,
                    "strips": groups_data.get(device_id, ())
                    if isinstance(groups_data, Mapping)
                    else (),
                }
                for device_id, cost in costs_data.items()
            ]
        else:
            devices_data = ()

    if isinstance(devices_data, Mapping):
        device_items: Sequence[Any] = [
            dict(spec, id=device_id) if isinstance(spec, Mapping) else {"id": device_id, "cost": spec}
            for device_id, spec in devices_data.items()
        ]
    else:
        device_items = devices_data if isinstance(devices_data, Sequence) else ()
        if not isinstance(devices_data, Sequence) or isinstance(devices_data, (str, bytes)):
            raise InvalidRetirementInput("'devices' must be a list or mapping")

    devices: list[DeviceSpec] = []
    seen_device_ids: set[str] = set()
    for index, raw_device in enumerate(device_items):
        if isinstance(raw_device, DeviceSpec):
            device = raw_device
        elif isinstance(raw_device, Mapping):
            device_id = str(raw_device.get("id", raw_device.get("device_id", f"device-{index}")))
            cost = _coerce_cost(
                raw_device.get("cost", raw_device.get("destruction_cost", raw_device.get("device_cost")))
            )
            strips = _coerce_strip_refs(
                raw_device.get("strips", raw_device.get("strip_indices", raw_device.get("rows", raw_device.get("indices")))),
                strip_count,
                strip_ids,
                name=f"device {device_id!r} strips",
            )
            device = DeviceSpec(id=device_id, cost=cost, strips=strips)
        elif isinstance(raw_device, Sequence) and not isinstance(raw_device, (str, bytes)):
            if len(raw_device) != 3:
                raise InvalidRetirementInput(
                    f"device[{index}] sequence form must be [id, cost, strip_indices]"
                )
            device_id = str(raw_device[0])
            cost = _coerce_cost(raw_device[1])
            strips = _coerce_strip_refs(
                raw_device[2], strip_count, strip_ids, name=f"device {device_id!r} strips"
            )
            device = DeviceSpec(id=device_id, cost=cost, strips=strips)
        else:
            raise InvalidRetirementInput(f"device[{index}] has an unsupported shape")

        if not device.id:
            raise InvalidRetirementInput(f"device[{index}] has an empty id")
        if device.id in seen_device_ids:
            raise InvalidRetirementInput(f"duplicate device id {device.id!r}")
        seen_device_ids.add(device.id)
        if not device.strips:
            raise InvalidRetirementInput(f"device {device.id!r} must own at least one strip")
        devices.append(device)

    queries_data = data.get("queries", data.get("linear_queries", ()))
    if not isinstance(queries_data, Sequence) or isinstance(queries_data, (str, bytes)):
        raise InvalidRetirementInput("'queries' must be a list")
    queries: list[QuerySpec] = []
    seen_query_ids: set[str] = set()
    for index, raw_query in enumerate(queries_data):
        if isinstance(raw_query, QuerySpec):
            query = raw_query
        elif isinstance(raw_query, Mapping):
            query_id = str(raw_query.get("id", raw_query.get("query_id", f"query-{index}")))
            coefficients_data = raw_query.get(
                "coefficients",
                raw_query.get("vector", raw_query.get("query", raw_query.get("coeff"))),
            )
            coefficients = _coerce_binary_vector(
                coefficients_data, n_columns, f"query {query_id!r}"
            )
            query = QuerySpec(id=query_id, coefficients=coefficients)
        else:
            query_id = f"query-{index}"
            coefficients = _coerce_binary_vector(
                raw_query, n_columns, f"query {query_id!r}"
            )
            query = QuerySpec(id=query_id, coefficients=coefficients)

        if not query.id:
            raise InvalidRetirementInput(f"query[{index}] has an empty id")
        if query.id in seen_query_ids:
            raise InvalidRetirementInput(f"duplicate query id {query.id!r}")
        seen_query_ids.add(query.id)
        queries.append(query)

    permanent_strips = _coerce_strip_refs(
        data.get(
            "permanent_strips",
            data.get("permanent_strip_indices", data.get("partner_strips", ())),
        ),
        strip_count,
        strip_ids,
        name="'permanent_strips'",
    )

    return RetirementRequest(
        matrix=matrix,
        devices=tuple(devices),
        queries=tuple(queries),
        target_column=target_column,
        permanent_strips=permanent_strips,
        strip_ids=strip_ids,
    )


def validate_request(request: RetirementRequest) -> None:
    """Validate cross-field references and device/query uniqueness."""
    if not isinstance(request, RetirementRequest):
        raise InvalidRetirementInput("expected a RetirementRequest")
    if not request.matrix:
        raise InvalidRetirementInput("matrix must contain at least one row")
    width = len(request.matrix[0])
    if width == 0:
        raise InvalidRetirementInput("matrix width must be positive")
    for index, row in enumerate(request.matrix):
        if len(row) != width or any(bit not in (0, 1) for bit in row):
            raise InvalidRetirementInput(f"matrix row {index} must be a binary vector of width {width}")
    if not 0 <= request.target_column < width:
        raise InvalidRetirementInput("target_column is outside the matrix width")

    strip_count = len(request.matrix)
    owner: dict[int, str] = {}
    device_ids: set[str] = set()
    for device in request.devices:
        if not device.id:
            raise InvalidRetirementInput("device ids must be non-empty")
        if device.id in device_ids:
            raise InvalidRetirementInput(f"duplicate device id {device.id!r}")
        device_ids.add(device.id)
        _coerce_cost(device.cost)
        if not device.strips:
            raise InvalidRetirementInput(f"device {device.id!r} must own at least one strip")
        if len(set(device.strips)) != len(device.strips):
            raise InvalidRetirementInput(f"device {device.id!r} lists a strip twice")
        for strip_index in device.strips:
            if not 0 <= strip_index < strip_count:
                raise InvalidRetirementInput(
                    f"device {device.id!r} references unknown strip {strip_index}"
                )
            if strip_index in owner:
                raise InvalidRetirementInput(
                    f"strip {strip_index} is owned by both {owner[strip_index]!r} and "
                    f"{device.id!r}; device groups must be disjoint"
                )
            owner[strip_index] = device.id

    if len(set(request.permanent_strips)) != len(request.permanent_strips):
        raise InvalidRetirementInput("permanent_strips contains duplicates")
    for strip_index in request.permanent_strips:
        if not 0 <= strip_index < strip_count:
            raise InvalidRetirementInput(f"permanent strip {strip_index} is out of range")

    query_ids: set[str] = set()
    for query in request.queries:
        if not query.id:
            raise InvalidRetirementInput("query ids must be non-empty")
        if query.id in query_ids:
            raise InvalidRetirementInput(f"duplicate query id {query.id!r}")
        query_ids.add(query.id)
        if len(query.coefficients) != width or any(bit not in (0, 1) for bit in query.coefficients):
            raise InvalidRetirementInput(
                f"query {query.id!r} must be a binary vector of width {width}"
            )

    if request.strip_ids is not None and len(request.strip_ids) != strip_count:
        raise InvalidRetirementInput("strip_ids length must equal matrix row count")


# ---------------------------------------------------------------------------
# Optimization
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _SearchDecision:
    cost: int | float
    destroyed_mask: int  # bit d corresponds to request.devices[d]
    nodes: int
    algorithm: str


def _is_feasible_basis(basis: GF2Basis, target_mask: int, query_masks: Sequence[int]) -> bool:
    if basis.contains(target_mask):
        return False
    return all(basis.contains(query_mask) for query_mask in query_masks)


def _search_exhaustive(
    request: RetirementRequest,
    row_masks: Sequence[int],
    query_masks: Sequence[int],
    permanent_set: set[int],
) -> _SearchDecision:
    device_count = len(request.devices)
    strip_count = len(request.matrix)
    target_mask = 1 << request.target_column

    best_cost: int | float | None = None
    best_mask = 0
    nodes = 0

    for destroyed_mask in range(1 << device_count):
        nodes += 1
        cost: int | float = 0
        removed_rows: set[int] = set()
        for device_index, device in enumerate(request.devices):
            if (destroyed_mask >> device_index) & 1:
                cost += device.cost
                for strip_index in device.strips:
                    # Partner copies are permanent even if their device is destroyed.
                    if strip_index not in permanent_set:
                        removed_rows.add(strip_index)

        remaining_rows = [
            row_masks[strip_index]
            for strip_index in range(strip_count)
            if strip_index not in removed_rows
        ]
        basis = GF2Basis(remaining_rows)
        if _is_feasible_basis(basis, target_mask, query_masks):
            if best_cost is None or cost < best_cost:
                best_cost = cost
                best_mask = destroyed_mask

    if best_cost is None:
        raise NoFeasiblePlanError(
            "No whole-device destruction set hides the target while retaining all queries"
        )
    return _SearchDecision(best_cost, best_mask, nodes, "exhaustive-subset-enumeration")


def _search_branch_bound(
    request: RetirementRequest,
    row_masks: Sequence[int],
    query_masks: Sequence[int],
    immutable_set: set[int],
) -> _SearchDecision:
    """Exact DFS over keep/destroy decisions.

    The state basis contains immutable strips plus strips from devices already
    decided to be kept.  At every node, destroying all not-yet-decided devices is
    a concrete candidate.  Branches that already reconstruct the target are
    impossible because later decisions can only add retained rows.  Non-negative
    costs make ``spent_destroyed_cost`` a safe lower bound for every extension.
    """
    device_count = len(request.devices)
    target_mask = 1 << request.target_column
    full_mask = (1 << device_count) - 1

    suffix_cost = [0] * (device_count + 1)
    for index in range(device_count - 1, -1, -1):
        suffix_cost[index] = suffix_cost[index + 1] + request.devices[index].cost

    initial_basis = GF2Basis(
        [row_masks[strip_index] for strip_index in sorted(immutable_set)]
    )

    best_cost: int | float | None = None
    best_mask = 0
    nodes = 0

    def dfs(
        position: int,
        basis: GF2Basis,
        destroyed_mask: int,
        spent_destroyed_cost: int | float,
    ) -> None:
        nonlocal best_cost, best_mask, nodes
        nodes += 1

        # Candidate: destroy every device at positions >= position.
        future_high_mask = full_mask ^ ((1 << position) - 1) if position < device_count else 0
        candidate_mask = destroyed_mask | future_high_mask
        candidate_cost = spent_destroyed_cost + suffix_cost[position]

        if best_cost is None or candidate_cost < best_cost:
            if _is_feasible_basis(basis, target_mask, query_masks):
                best_cost = candidate_cost
                best_mask = candidate_mask

        # Keeping more processed/future devices can only enlarge this basis.
        if basis.contains(target_mask):
            return

        # Every extension costs at least the cost already committed to destroyed.
        if best_cost is not None and spent_destroyed_cost >= best_cost:
            return

        if position == device_count:
            return

        device = request.devices[position]

        # Explore keeping first: it avoids this device's destruction cost and
        # usually reaches a low-cost incumbent quickly.
        kept_basis = basis.copy()
        for strip_index in device.strips:
            kept_basis.add(row_masks[strip_index])
        dfs(position + 1, kept_basis, destroyed_mask, spent_destroyed_cost)

        # Destroy the whole device.
        dfs(
            position + 1,
            basis,
            destroyed_mask | (1 << position),
            spent_destroyed_cost + device.cost,
        )

    dfs(0, initial_basis, 0, 0)

    if best_cost is None:
        raise NoFeasiblePlanError(
            "No whole-device destruction set hides the target while retaining all queries"
        )
    return _SearchDecision(best_cost, best_mask, nodes, "gf2-branch-and-bound-dfs")


def _build_plan(
    request: RetirementRequest,
    decision: _SearchDecision,
    row_masks: Sequence[int],
) -> RetirementPlan:
    strip_count = len(request.matrix)
    n_columns = len(request.matrix[0])
    target_column = request.target_column
    target_mask = 1 << target_column
    permanent_set = set(request.permanent_strips)

    destroyed_indices = tuple(
        index for index in range(len(request.devices)) if (decision.destroyed_mask >> index) & 1
    )
    destroyed_device_ids = tuple(request.devices[index].id for index in destroyed_indices)

    removed_rows: set[int] = set()
    destroyed_device_output: list[dict[str, Any]] = []
    strip_labels = request.strip_ids or tuple(f"strip-{index}" for index in range(strip_count))

    for device_index in destroyed_indices:
        device = request.devices[device_index]
        destroyed_device_output.append(
            {
                "id": device.id,
                "cost": device.cost,
                "strip_indices": list(device.strips),
                "strip_ids": [strip_labels[strip_index] for strip_index in device.strips],
            }
        )
        for strip_index in device.strips:
            if strip_index not in permanent_set:
                removed_rows.add(strip_index)

    remaining_indices = tuple(
        strip_index
        for strip_index in range(strip_count)
        if strip_index not in removed_rows
    )
    remaining_labels = tuple(strip_labels[strip_index] for strip_index in remaining_indices)
    remaining_rows = [row_masks[strip_index] for strip_index in remaining_indices]

    # Final independent linear-algebra checks before attaching proof data.
    final_basis = GF2Basis(remaining_rows)
    if final_basis.contains(target_mask):
        raise RetirementPlanningError("internal error: selected plan still reconstructs target")

    witness = find_target_witness(remaining_rows, n_columns, target_column)
    if witness is None:
        raise RetirementPlanningError("internal error: could not construct target counterexample")

    base_sample_mask = (1 << n_columns) - 1
    other_sample_mask = base_sample_mask ^ witness
    sample_a = mask_to_vector(base_sample_mask, n_columns)
    sample_b = mask_to_vector(other_sample_mask, n_columns)
    difference = mask_to_vector(witness, n_columns)
    values_a = tuple(gf2_dot(row, base_sample_mask) for row in remaining_rows)
    values_b = tuple(gf2_dot(row, other_sample_mask) for row in remaining_rows)

    counterexample = Counterexample(
        target_column=target_column,
        sample_a=sample_a,
        sample_b=sample_b,
        target_value_a=sample_a[target_column],
        target_value_b=sample_b[target_column],
        difference_vector=difference,
        remaining_strip_indices=remaining_indices,
        remaining_strip_ids=remaining_labels,
        strip_values_a=values_a,
        strip_values_b=values_b,
        strips_identical=values_a == values_b,
        target_differs=sample_a[target_column] != sample_b[target_column],
    )
    if not counterexample.strips_identical or not counterexample.target_differs:
        raise RetirementPlanningError("internal error: generated counterexample failed verification")

    query_plans: list[QueryReconstruction] = []
    for query in request.queries:
        query_mask = vector_to_mask(query.coefficients)
        coefficients_list = solve_row_combination(remaining_rows, query_mask)
        if coefficients_list is None:
            raise RetirementPlanningError(
                f"internal error: query {query.id!r} is not reconstructible after optimization"
            )
        coefficients = tuple(coefficients_list)

        reconstructed_mask = 0
        expression_terms: list[str] = []
        reconstructed_value_a = 0
        reconstructed_value_b = 0
        for position, coefficient in enumerate(coefficients):
            if coefficient:
                reconstructed_mask ^= remaining_rows[position]
                expression_terms.append(remaining_labels[position])
                reconstructed_value_a ^= values_a[position]
                reconstructed_value_b ^= values_b[position]

        vector_verified = reconstructed_mask == query_mask
        query_value_a = gf2_dot(query_mask, base_sample_mask)
        query_value_b = gf2_dot(query_mask, other_sample_mask)
        evaluation = {
            "query_value_sample_a": query_value_a,
            "query_value_sample_b": query_value_b,
            "reconstructed_value_sample_a": reconstructed_value_a,
            "reconstructed_value_sample_b": reconstructed_value_b,
            "matches_counterexample": bool(
                query_value_a == reconstructed_value_a
                and query_value_b == reconstructed_value_b
                and query_value_a == query_value_b
            ),
        }
        if not vector_verified or not evaluation["matches_counterexample"]:
            raise RetirementPlanningError(
                f"internal error: reconstruction verification failed for query {query.id!r}"
            )

        query_plans.append(
            QueryReconstruction(
                query_id=query.id,
                coefficients=coefficients,
                coefficient_strip_indices=remaining_indices,
                coefficient_strip_ids=remaining_labels,
                expression=" ⊕ ".join(expression_terms) if expression_terms else "0",
                vector_verified=vector_verified,
                sample_evaluation=evaluation,
            )
        )

    total_cost = sum(request.devices[index].cost for index in destroyed_indices)
    notes = (
        "All matrix arithmetic is over GF(2); XOR is addition modulo 2.",
        "Permanent_strips remain in the retained set even when their owning device is destroyed.",
        "The counterexample is synthetic and proves non-uniqueness of the target column.",
    )

    return RetirementPlan(
        status="optimal",
        total_cost=total_cost,
        destroyed_devices=tuple(destroyed_device_output),
        destroyed_device_ids=destroyed_device_ids,
        remaining_strip_indices=remaining_indices,
        remaining_strip_ids=remaining_labels,
        query_reconstructions=tuple(query_plans),
        counterexample=counterexample,
        algorithm=decision.algorithm,
        search_nodes=decision.nodes,
        notes=notes,
    )


def plan_retirement(
    request: RetirementRequest | Mapping[str, Any],
    *,
    method: str = "branch_bound",
) -> RetirementPlan:
    """Find and prove the minimum-cost whole-device destruction plan.

    Parameters
    ----------
    request:
        A :class:`RetirementRequest` or a JSON-friendly mapping accepted by
        :func:`request_from_dict`.
    method:
        ``"branch_bound"`` (default, exact DFS with pruning) or
        ``"exhaustive"`` (enumerate every device subset; useful for auditing
        small instances and cross-checking).
    """
    if isinstance(request, RetirementRequest):
        normalized = request
    elif isinstance(request, Mapping):
        normalized = request_from_dict(request)
    else:
        raise InvalidRetirementInput("request must be a RetirementRequest or mapping")

    validate_request(normalized)

    row_masks = [vector_to_mask(row) for row in normalized.matrix]
    query_masks = [vector_to_mask(query.coefficients) for query in normalized.queries]
    permanent_set = set(normalized.permanent_strips)

    # Rows not assigned to any destroyable device are always part of the archive
    # and therefore behave as immutable retained strips.
    owner_index: list[int | None] = [None] * len(normalized.matrix)
    for device_index, device in enumerate(normalized.devices):
        for strip_index in device.strips:
            owner_index[strip_index] = device_index
    immutable_set = set(permanent_set)
    for strip_index, owner in enumerate(owner_index):
        if owner is None:
            immutable_set.add(strip_index)

    target_mask = 1 << normalized.target_column

    # If the immutable rows already determine the target, no device destruction
    # can remove them.
    immutable_basis = GF2Basis(
        [row_masks[strip_index] for strip_index in sorted(immutable_set)]
    )
    if immutable_basis.contains(target_mask):
        raise NoFeasiblePlan(
            "The target column is already reconstructible from permanent/ungrouped strips"
        )

    # Deleting rows cannot create new query span, so an unevaluable query makes
    # the whole problem impossible.
    full_basis = GF2Basis(row_masks)
    for query in normalized.queries:
        if not full_basis.contains(vector_to_mask(query.coefficients)):
            raise NoFeasiblePlan(
                f"Query {query.id!r} is not evaluable from the complete strip matrix"
            )

    if method == "exhaustive":
        decision = _search_exhaustive(
            normalized, row_masks, query_masks, permanent_set
        )
    elif method in ("branch_bound", "auto"):
        decision = _search_branch_bound(
            normalized, row_masks, query_masks, immutable_set
        )
    else:
        raise InvalidRetirementInput(
            f"unknown method {method!r}; expected 'branch_bound' or 'exhaustive'"
        )

    return _build_plan(normalized, decision, row_masks)


def plan_retirement_from_dict(data: Mapping[str, Any], *, method: str = "branch_bound") -> RetirementPlan:
    """Convenience wrapper for dictionary/JSON inputs."""
    return plan_retirement(request_from_dict(data), method=method)


# ---------------------------------------------------------------------------
# Command-line interface
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compute a minimum-cost whole-device retirement plan for XOR strips."
    )
    parser.add_argument(
        "input",
        nargs="?",
        help="Path to a JSON request file. Omit to read JSON from stdin.",
    )
    parser.add_argument("--output", "-o", help="Write the JSON plan to this path instead of stdout.")
    parser.add_argument(
        "--method",
        choices=("branch_bound", "exhaustive"),
        default="branch_bound",
        help="Exact search method (default: branch_bound).",
    )
    args = parser.parse_args(argv)

    try:
        if args.input:
            raw_text = Path(args.input).read_text(encoding="utf-8")
        else:
            raw_text = sys.stdin.read()
        data = json.loads(raw_text)
        plan = plan_retirement(data, method=args.method)
        output = plan.to_json() + "\n"
        if args.output:
            Path(args.output).write_text(output, encoding="utf-8")
        else:
            print(output, end="")
        return 0
    except (RetirementPlanningError, json.JSONDecodeError, OSError) as exc:
        print(f"retirement-planner: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
