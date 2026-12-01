"""Domain model for the data-centre demand-charge scheduling problem.

Conventions (see README for the full unit discussion)
-----------------------------------------------------

* The horizon has ``T`` equal sampling segments indexed ``0..T-1``.
* ``loads[t]`` and every grid draw ``g[t]`` are **energy per segment** in a
  fixed energy unit (kWh when ``soc_step_kwh=1`` and numbers are kWh).
* A segment lasts ``segment_hours`` hours (default 1).  The average power of a
  segment is ``energy / segment_hours``.
* The battery is **discretised**: its state of charge is an integer number of
  ``soc_step_kwh`` steps in ``0..capacity_steps``.  A decision ``u`` is an
  integer change of the stored charge in steps per segment:

  - ``u > 0``: charge ``u`` battery-side steps; grid energy consumed is
    ``u * soc_step_kwh / charge_efficiency``;
  - ``u < 0``: discharge ``-u`` battery-side steps; grid energy delivered to
    the load is ``-u * soc_step_kwh * discharge_efficiency``;
  - ``u == 0``: idle.

  The SOC update is exactly ``soc_end = soc_start + u``.  Conversion losses
  only affect the grid-side energy balance.  Round-trip efficiency is
  ``charge_efficiency * discharge_efficiency``.
* Grid draw (energy taken from the meter in segment ``t``) is::

      g[t] = loads[t] + charge_grid[t] - discharge_delivered[t]

  and the model forbids export (``g[t] >= 0``); battery discharge may therefore
  never exceed the segment load.
* A :class:`Notice` is a curtailment (限电) message published at boundary
  ``arrive_at`` (the boundary immediately before segment ``arrive_at``).  It
  caps the grid draw of segments ``start..end`` (inclusive) at ``grid_cap``.
  A scheduler may only use notices with ``arrive_at <= t`` when choosing the
  action for segment ``t``.
* A :class:`Scenario` is one possible notification trajectory (one world).
  Loads and tariffs are common to all scenarios; only notices differ.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Sequence

from .numerics import F, Number


class SchedulerError(Exception):
    """Base class for library errors."""


class ValidationError(SchedulerError):
    """Raised when a problem description is internally inconsistent."""


class InfeasibleError(SchedulerError):
    """Raised when no executable policy can satisfy every scenario."""

    def __init__(self, message: str, violations: Sequence[dict[str, Any]] | None = None):
        super().__init__(message)
        self.violations = list(violations or [])


@dataclass(frozen=True)
class Notice:
    """A curtailment notification.

    Attributes
    ----------
    notice_id:
        Stable identifier of the notification content.  Identical messages in
        different scenarios should use the same id/content so the scenario
        tree can merge them into one information state.
    arrive_at:
        Boundary index at which the message is published.  It is known before
        deciding segment ``arrive_at``.
    start, end:
        Inclusive range of segments during which the grid import cap applies.
    grid_cap:
        Maximum allowed grid energy draw per affected segment (same energy
        unit as ``loads``).
    """

    notice_id: str
    arrive_at: int
    start: int
    end: int
    grid_cap: Fraction

    def fingerprint(self) -> tuple[Any, ...]:
        """Hashable content signature used to build information states."""
        return (
            self.notice_id,
            int(self.arrive_at),
            int(self.start),
            int(self.end),
            self.grid_cap,
        )

    def covers(self, t: int) -> bool:
        return self.start <= t <= self.end


@dataclass(frozen=True)
class Scenario:
    """One possible world: a notification trajectory."""

    scenario_id: str
    notices: tuple[Notice, ...] = field(default_factory=tuple)
    kind: str = "curtailment"  # "normal" (no curtailment) or "curtailment"

    def active_cap(self, t: int) -> Fraction | None:
        """Tightest grid cap physically in force in this scenario at t."""
        caps = [n.grid_cap for n in self.notices if n.covers(t)]
        return min(caps) if caps else None


@dataclass
class BatterySpec:
    """Discrete battery specification (all rates in SOC-steps per segment)."""

    capacity_steps: int
    initial_soc: int
    charge_rate_steps: int
    discharge_rate_steps: int
    soc_step_kwh: Fraction = field(default_factory=lambda: Fraction(1))
    charge_efficiency: Fraction = field(default_factory=lambda: Fraction(1))
    discharge_efficiency: Fraction = field(default_factory=lambda: Fraction(1))
    unit_label: str = "step"

    def __post_init__(self) -> None:
        self.capacity_steps = int(self.capacity_steps)
        self.initial_soc = int(self.initial_soc)
        self.charge_rate_steps = int(self.charge_rate_steps)
        self.discharge_rate_steps = int(self.discharge_rate_steps)
        self.soc_step_kwh = F(self.soc_step_kwh)
        self.charge_efficiency = F(self.charge_efficiency)
        self.discharge_efficiency = F(self.discharge_efficiency)
        if self.capacity_steps < 1:
            raise ValidationError("battery.capacity_steps must be >= 1")
        if not (0 <= self.initial_soc <= self.capacity_steps):
            raise ValidationError("battery.initial_soc outside [0, capacity_steps]")
        if self.charge_rate_steps < 0 or self.discharge_rate_steps < 0:
            raise ValidationError("battery rates must be non-negative")
        if not (0 < self.charge_efficiency <= 1 and 0 < self.discharge_efficiency <= 1):
            raise ValidationError("efficiencies must lie in (0, 1]")
        if self.soc_step_kwh <= 0:
            raise ValidationError("soc_step_kwh must be positive")

    @classmethod
    def from_kwh(
        cls,
        *,
        capacity_kwh: Number,
        initial_soc_kwh: Number,
        charge_rate_kw: Number,
        discharge_rate_kw: Number,
        segment_hours: Number = 1,
        soc_step_kwh: Number = 1,
        charge_efficiency: Number = 1,
        discharge_efficiency: Number = 1,
    ) -> "BatterySpec":
        """Convenience constructor from physical kWh/kW ratings.

        Rates are converted to discrete steps per segment using
        ``steps_per_segment = rate_kw * segment_hours / soc_step_kwh``; the
        integer rate is rounded *down* so the discrete model never exceeds the
        physical rating.  Capacity/initial SOC are rounded to the step grid.
        """
        step = F(soc_step_kwh)
        hours = F(segment_hours)
        cap_steps = int(round(F(capacity_kwh) / step))
        init_steps = int(round(F(initial_soc_kwh) / step))
        c_rate = int(F(charge_rate_kw) * hours / step)
        d_rate = int(F(discharge_rate_kw) * hours / step)
        return cls(
            capacity_steps=cap_steps,
            initial_soc=min(max(init_steps, 0), cap_steps),
            charge_rate_steps=max(c_rate, 0),
            discharge_rate_steps=max(d_rate, 0),
            soc_step_kwh=step,
            charge_efficiency=F(charge_efficiency),
            discharge_efficiency=F(discharge_efficiency),
            unit_label="kWh-step",
        )


@dataclass
class Problem:
    """A complete scheduling instance (all numeric fields exact Fractions)."""

    loads: tuple[Fraction, ...]
    prices: tuple[Fraction, ...]
    battery: BatterySpec
    scenarios: tuple[Scenario, ...]
    pre_draws: tuple[Fraction, Fraction]
    demand_price: Fraction
    segment_hours: Fraction = field(default_factory=lambda: Fraction(1))
    maintenance_end: int | None = None
    maintenance_min_soc: int = 0
    demand_window: int = 3

    @property
    def T(self) -> int:
        return len(self.loads)

    @property
    def demand_rate(self) -> Fraction:
        """Multiplier turning a 3-segment mean energy into a demand charge.

        Demand charge = ``demand_price [currency/kW] * max mean power [kW]``
        and mean power = mean per-segment energy / ``segment_hours``.
        """
        return self.demand_price / self.segment_hours

    def scenario_by_id(self, scenario_id: str) -> Scenario:
        for s in self.scenarios:
            if s.scenario_id == scenario_id:
                return s
        raise KeyError(scenario_id)


def make_notice(
    notice_id: str,
    *,
    arrive_at: int,
    start: int,
    end: int,
    grid_cap: Number,
) -> Notice:
    """Construct and validate a :class:`Notice`."""
    cap = F(grid_cap)
    if cap < 0:
        raise ValidationError(f"notice {notice_id}: grid_cap must be >= 0")
    if not (0 <= arrive_at):
        raise ValidationError(f"notice {notice_id}: arrive_at must be >= 0")
    if start < 0 or end < start:
        raise ValidationError(f"notice {notice_id}: require 0 <= start <= end")
    return Notice(
        notice_id=str(notice_id),
        arrive_at=int(arrive_at),
        start=int(start),
        end=int(end),
        grid_cap=cap,
    )


def make_problem(
    loads: Sequence[Number],
    prices: Sequence[Number],
    battery: BatterySpec,
    scenarios: Sequence[Scenario],
    pre_draws: Sequence[Number],
    demand_price: Number,
    *,
    segment_hours: Number = 1,
    maintenance_end: int | None = None,
    maintenance_min_soc: int = 0,
    demand_window: int = 3,
) -> Problem:
    """Build and validate a :class:`Problem` from public numeric inputs."""
    load_f = tuple(F(x) for x in loads)
    price_f = tuple(F(x) for x in prices)
    if len(load_f) == 0:
        raise ValidationError("loads must contain at least one segment")
    T = len(load_f)
    if len(price_f) != T:
        raise ValidationError(f"prices length {len(price_f)} != loads length {T}")
    if any(p < 0 for p in price_f):
        raise ValidationError("prices must be non-negative")
    if any(l < 0 for l in load_f):
        raise ValidationError("loads must be non-negative")
    if demand_window != 3:
        # The task specification fixes the demand window at three segments.
        raise ValidationError("demand_window is fixed at 3 by the problem spec")
    pre = tuple(F(x) for x in pre_draws)
    if len(pre) != demand_window - 1:
        raise ValidationError(
            f"pre_draws must contain exactly {demand_window - 1} segments "
            "(the two segments before the horizon)"
        )
    if any(x < 0 for x in pre):
        raise ValidationError("pre_draws must be non-negative")
    if not scenarios:
        raise ValidationError("at least one scenario is required")
    ids = [s.scenario_id for s in scenarios]
    if len(set(ids)) != len(ids):
        raise ValidationError(f"duplicate scenario ids: {ids}")
    for sc in scenarios:
        for n in sc.notices:
            if n.start >= T or n.end >= T:
                raise ValidationError(
                    f"notice {n.notice_id} in scenario {sc.scenario_id} references "
                    f"segment outside 0..{T - 1}"
                )
            if n.arrive_at > T:
                raise ValidationError(
                    f"notice {n.notice_id} arrives at {n.arrive_at} after the horizon"
                )
    dp = F(demand_price)
    if dp < 0:
        raise ValidationError("demand_price must be non-negative")
    hours = F(segment_hours)
    if hours <= 0:
        raise ValidationError("segment_hours must be positive")
    if maintenance_end is not None:
        m = int(maintenance_end)
        if not (0 <= m < T):
            raise ValidationError(f"maintenance_end {m} outside 0..{T - 1}")
        if not (0 <= int(maintenance_min_soc) <= battery.capacity_steps):
            raise ValidationError("maintenance_min_soc outside battery capacity")
    return Problem(
        loads=load_f,
        prices=price_f,
        battery=battery,
        scenarios=tuple(scenarios),
        pre_draws=(pre[0], pre[1]),
        demand_price=dp,
        segment_hours=hours,
        maintenance_end=maintenance_end,
        maintenance_min_soc=int(maintenance_min_soc),
        demand_window=demand_window,
    )


def grid_draw_for_u(load: Fraction, battery: BatterySpec, u: int) -> Fraction:
    """Grid energy draw for segment load and discrete battery action ``u``."""
    step_energy = battery.soc_step_kwh
    if u > 0:
        return load + Fraction(u) * step_energy / battery.charge_efficiency
    if u < 0:
        delivered = Fraction(-u) * step_energy * battery.discharge_efficiency
        return load - delivered
    return load


def action_violations(
    problem: Problem,
    t: int,
    soc: int,
    u: int,
    cap: Fraction | None,
    floor_soc_end: int | None = None,
) -> list[str]:
    """Return a list of human-readable constraint violations for one action."""
    b = problem.battery
    errs: list[str] = []
    if not (-b.discharge_rate_steps <= u <= b.charge_rate_steps):
        errs.append(
            f"t={t}: action u={u} outside rate bounds "
            f"[-{b.discharge_rate_steps}, {b.charge_rate_steps}]"
        )
    soc_end = soc + u
    if soc_end < 0 or soc_end > b.capacity_steps:
        errs.append(
            f"t={t}: SOC {soc}+({u})={soc_end} outside [0,{b.capacity_steps}]"
        )
    g = grid_draw_for_u(problem.loads[t], b, u)
    if g < 0:
        errs.append(f"t={t}: grid draw {g} < 0 (discharge exceeds load / export)")
    if cap is not None and g > cap:
        errs.append(f"t={t}: grid draw {fmt_frac(g)} exceeds curtailment cap {fmt_frac(cap)}")
    if floor_soc_end is not None and soc_end < floor_soc_end:
        errs.append(
            f"t={t} (maintenance end): SOC end {soc_end} < required minimum {floor_soc_end}"
        )
    return errs


def fmt_frac(x: Fraction) -> str:
    if x.denominator == 1:
        return str(x.numerator)
    return f"{float(x):.4f}"
