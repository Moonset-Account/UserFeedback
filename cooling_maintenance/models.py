"""Data model for cooling-maintenance replay verification.

All quantities are integers and share one unit (e.g. kW).  Time is divided into
*time cells* (格).  A cell is identified by its integer index; a replay order
covers ``[0, cells)``.

Units and semantics
-------------------
* A cooling unit may serve several *service regions*.  ``capacity[region]`` is
  the maximum cooling it can deliver to that region in one cell.
  ``cell_limit`` caps the unit's total delivery across all regions in one cell
  (default: the sum of its per-region capacities).  Cooling is never banked:
  anything not used in a cell is lost.
* A cabinet belongs to exactly one region.  ``heat[i]`` is the heat generated in
  cell ``i``.  ``initial_margin`` is the thermal margin available at the start
  of cell 0.  ``margin_capacity`` (default: ``initial_margin``) is the design
  headroom, i.e. the largest margin that can be stored.
* Cooling delivered to a cabinet first covers the heat generated in that cell.
  If delivery falls short, the deficit is drawn from the thermal margin.  If
  delivery exceeds the generated heat, the surplus recedes accumulated heat,
  restoring margin up to ``margin_capacity``.  The margin may never go below
  zero; a replay fails at the first cell where it would.
* A *switch* submitted for a unit at cell ``s`` takes it offline for cell ``s``.
  It then returns through the spin-up table: cell ``s + k`` (``1 <= k <
  spin_up``) runs at ``ramp_percent[k-1]`` percent of nominal capacity, and
  cell ``s + spin_up`` and later run at full capacity.  A cell's percentage is
  the minimum over all switches whose windows cover it.  Switch windows may be
  truncated by the end of the replay window.
* The per-cell cooling a unit may deliver to a region is its nominal capacity
  for that region scaled by the current percentage, rounded down.  The unit's
  total per-cell limit is scaled the same way.

This module only checks an already-submitted schedule; it never decides one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional, Sequence


class ReplayInputError(ValueError):
    """Raised when an order is structurally invalid.

    A structurally valid but infeasible order is *not* an error: it is reported
    through ``ReplayResult`` with a first failure point.
    """


def default_ramp_percent(spin_up: int) -> tuple[int, ...]:
    """Evenly spaced spin-up percentages for cells after the switch cell.

    ``spin_up`` is the number of cells until full capacity.  Cell ``s`` itself
    is offline, so ``spin_up - 1`` ramp entries are required.  The default is a
    linear ramp: ``100 * k // spin_up`` for ``k = 1 .. spin_up - 1``.
    """
    if spin_up < 1:
        raise ReplayInputError("spin_up must be >= 1")
    return tuple(100 * k // spin_up for k in range(1, spin_up))


def _require_int(value: object, what: str, minimum: Optional[int] = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ReplayInputError(f"{what} must be an int")
    if minimum is not None and value < minimum:
        raise ReplayInputError(f"{what} must be >= {minimum}")
    return value


@dataclass(frozen=True)
class CoolingUnit:
    """A cooling unit with per-region ceilings and a spin-up table.

    ``ramp_percent`` must hold exactly ``spin_up - 1`` integers in ``0..100``.
    When omitted, :func:`default_ramp_percent` is used.
    """

    uid: str
    capacity: Mapping[str, int]
    cell_limit: Optional[int] = None
    ramp_percent: Optional[Sequence[int]] = None

    def __post_init__(self) -> None:
        if not isinstance(self.uid, str) or not self.uid:
            raise ReplayInputError("unit uid must be a non-empty string")
        if not isinstance(self.capacity, Mapping) or not self.capacity:
            raise ReplayInputError(f"unit {self.uid!r} must serve at least one region")
        caps: dict[str, int] = {}
        for region, cap in self.capacity.items():
            if not isinstance(region, str) or not region:
                raise ReplayInputError(f"unit {self.uid!r} has an empty region name")
            caps[region] = _require_int(cap, f"capacity of {self.uid!r} for {region!r}", 0)
        object.__setattr__(self, "capacity", caps)
        if self.cell_limit is not None:
            _require_int(self.cell_limit, f"cell_limit of {self.uid!r}", 0)
        if self.ramp_percent is not None:
            ramp = tuple(self.ramp_percent)
            for k, pct in enumerate(ramp):
                _require_int(pct, f"ramp_percent[{k}] of {self.uid!r}", 0)
                if pct > 100:
                    raise ReplayInputError(
                        f"ramp_percent[{k}] of {self.uid!r} must be <= 100"
                    )
            object.__setattr__(self, "ramp_percent", ramp)

    @property
    def nominal_cell_limit(self) -> int:
        if self.cell_limit is not None:
            return self.cell_limit
        return sum(self.capacity.values())

    def ramp_for(self, spin_up: int) -> tuple[int, ...]:
        if self.ramp_percent is not None:
            return tuple(self.ramp_percent)
        return default_ramp_percent(spin_up)


@dataclass(frozen=True)
class Cabinet:
    """A cabinet and its heat profile."""

    cid: str
    region: str
    heat: Sequence[int]
    initial_margin: int
    margin_capacity: Optional[int] = None

    def __post_init__(self) -> None:
        if not isinstance(self.cid, str) or not self.cid:
            raise ReplayInputError("cabinet cid must be a non-empty string")
        if not isinstance(self.region, str) or not self.region:
            raise ReplayInputError(f"cabinet {self.cid!r} needs a region")
        heat = tuple(self.heat)
        object.__setattr__(self, "heat", heat)
        if not heat:
            raise ReplayInputError(f"cabinet {self.cid!r} has no heat profile")
        for i, q in enumerate(heat):
            _require_int(q, f"heat of {self.cid!r} at cell {i}", 0)
        _require_int(self.initial_margin, f"initial_margin of {self.cid!r}", 0)
        if self.margin_capacity is not None:
            _require_int(self.margin_capacity, f"margin_capacity of {self.cid!r}", 0)
            if self.initial_margin > self.margin_capacity:
                raise ReplayInputError(
                    f"initial_margin of {self.cid!r} exceeds its margin_capacity"
                )

    @property
    def cells(self) -> int:
        return len(self.heat)

    @property
    def effective_margin_capacity(self) -> int:
        if self.margin_capacity is None:
            return self.initial_margin
        return self.margin_capacity


@dataclass(frozen=True)
class Switch:
    """A submitted maintenance switch-off of ``unit`` starting at ``cell``."""

    unit: str
    cell: int

    def __post_init__(self) -> None:
        if not isinstance(self.unit, str) or not self.unit:
            raise ReplayInputError("switch unit must be a non-empty string")
        _require_int(self.cell, "switch cell", 0)


@dataclass(frozen=True)
class MaintenanceOrder:
    """A complete offline replay order.

    ``regions`` maps a region name to the units that may serve it.  Its
    declaration order is also the priority order used when a shared unit is
    oversubscribed at one cell.
    """

    units: Sequence[CoolingUnit]
    regions: Mapping[str, Sequence[str]]
    cabinets: Sequence[Cabinet]
    switches: Sequence[Switch] = field(default_factory=tuple)
    spin_up: int = 2

    def __post_init__(self) -> None:
        units = tuple(self.units)
        cabinets = tuple(self.cabinets)
        switches = tuple(self.switches)
        object.__setattr__(self, "units", units)
        object.__setattr__(self, "cabinets", cabinets)
        object.__setattr__(self, "switches", switches)
        _require_int(self.spin_up, "spin_up", 1)

        if not units:
            raise ReplayInputError("at least one cooling unit is required")
        by_uid: dict[str, CoolingUnit] = {}
        for unit in units:
            if unit.uid in by_uid:
                raise ReplayInputError(f"duplicate unit {unit.uid!r}")
            by_uid[unit.uid] = unit

        if not isinstance(self.regions, Mapping) or not self.regions:
            raise ReplayInputError("at least one region is required")
        regions: dict[str, tuple[str, ...]] = {}
        for region, uids in self.regions.items():
            if not isinstance(region, str) or not region:
                raise ReplayInputError("region name must be a non-empty string")
            uid_list = tuple(uids)
            if not uid_list:
                raise ReplayInputError(f"region {region!r} has no cooling units")
            if len(set(uid_list)) != len(uid_list):
                raise ReplayInputError(f"region {region!r} lists a unit twice")
            regions[region] = uid_list
        object.__setattr__(self, "regions", regions)

        for region, uid_list in regions.items():
            for uid in uid_list:
                if uid not in by_uid:
                    raise ReplayInputError(f"region {region!r} references unknown unit {uid!r}")
                if region not in by_uid[uid].capacity:
                    raise ReplayInputError(
                        f"unit {uid!r} is listed for region {region!r} but has no capacity there"
                    )
        for unit in units:
            for region in unit.capacity:
                if region not in regions:
                    raise ReplayInputError(f"unit {unit.uid!r} serves unknown region {region!r}")
                if unit.uid not in regions[region]:
                    raise ReplayInputError(
                        f"unit {unit.uid!r} has capacity for {region!r} but is not listed there"
                    )
            ramp = unit.ramp_for(self.spin_up)
            if len(ramp) != self.spin_up - 1:
                raise ReplayInputError(
                    f"unit {unit.uid!r} needs {self.spin_up - 1} ramp_percent "
                    f"entries for spin_up={self.spin_up}, got {len(ramp)}"
                )

        seen_cabs: set[str] = set()
        for cab in cabinets:
            if cab.cid in seen_cabs:
                raise ReplayInputError(f"duplicate cabinet {cab.cid!r}")
            seen_cabs.add(cab.cid)
            if cab.region not in regions:
                raise ReplayInputError(f"cabinet {cab.cid!r} uses unknown region {cab.region!r}")

        seen_switch: set[tuple[str, int]] = set()
        for sw in switches:
            if sw.unit not in by_uid:
                raise ReplayInputError(f"switch references unknown unit {sw.unit!r}")
            key = (sw.unit, sw.cell)
            if key in seen_switch:
                raise ReplayInputError(
                    f"duplicate switch for unit {sw.unit!r} at cell {sw.cell}"
                )
            seen_switch.add(key)

        horizon = self.cells  # also validates that all heat profiles agree
        for sw in switches:
            if sw.cell >= horizon:
                raise ReplayInputError(
                    f"switch for unit {sw.unit!r} at cell {sw.cell} lies outside the "
                    f"{horizon}-cell replay window"
                )

    @property
    def cells(self) -> int:
        """Number of time cells in the order (all heat profiles must agree)."""
        if not self.cabinets:
            return 0
        lengths = {cab.cells for cab in self.cabinets}
        if len(lengths) > 1:
            raise ReplayInputError(
                "all cabinets must have the same number of heat cells: "
                + ", ".join(str(n) for n in sorted(lengths))
            )
        return lengths.pop()


def units_by_uid(units: Iterable[CoolingUnit]) -> dict[str, CoolingUnit]:
    return {unit.uid: unit for unit in units}
