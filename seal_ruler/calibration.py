"""Calibration model and exact distance-bound derivation.

Two equivalent entry representations are supported:

* :meth:`RulerCalibration.from_tick_intervals` — the literal reading of the
  problem statement: one ordered tick per row with its pixel coordinate and
  the interval of its true length/reading ``[T_k^-, T_k^+]``.  The piecewise
  linear mapping knots are the (uncertain) tick true coordinates; the
  stretch ratio of cell ``i`` is ``r_i = (T_{i+1}-T_i)/w_i``.  Joint
  extrema are solved with the stdlib LP engine.

* :meth:`RulerCalibration.from_cell_lengths` — calibration data expressed as
  one true-length interval per cell ``[L_i^-, L_i^+]`` (the true length of
  the graduation interval between two neighbouring ticks).  Then
  ``r_i in [L_i^-/w_i, L_i^+/w_i]`` are independent ratio boxes and the
  cap chain admits the exact linear-time envelope propagation in
  :func:`seal_ruler.solver.chain_ratio_envelopes`.

Both representations implement the same query semantics: endpoints are scalar
pixel coordinates along the edge inside the calibrated span; the gap is the
piecewise-linear interpolation of the calibrated mapping and its shortest and
longest feasible values are returned as :class:`Bounds`.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from collections.abc import Sequence

from .errors import EndpointOutOfRange, InvalidCalibrationData, IncompatibleCalibration
from .solver import ChainEnvelope, chain_ratio_envelopes, solve_lp_min


@dataclass(frozen=True)
class Bounds:
    """An inclusive interval ``[lower, upper]`` of feasible true lengths."""

    lower: float
    upper: float

    def __post_init__(self) -> None:
        if self.lower > self.upper + 1e-12 * max(1.0, abs(self.lower), abs(self.upper)):
            raise InvalidCalibrationData(
                f"bounds lower {self.lower} > upper {self.upper}"
            )

    @property
    def width(self) -> float:
        return self.upper - self.lower

    def contains(self, value: float, *, tol: float = 1e-12) -> bool:
        scale = max(1.0, abs(self.lower), abs(self.upper), abs(value))
        e = tol * scale
        return self.lower - e <= value <= self.upper + e

    def as_tuple(self) -> tuple[float, float]:
        return (self.lower, self.upper)

    def to_dict(self) -> dict:
        return {"lower": self.lower, "upper": self.upper, "width": self.width}


@dataclass
class CalibrationReport:
    """Human/machine readable summary of a calibration and its envelopes."""

    name: str
    kind: str
    n_ticks: int
    n_cells: int
    pixels: list[float]
    cell_widths: list[float]
    change_mode: str
    ratio_change_limit: float | None
    feasible: bool
    ratio_low: list[float] | None = None
    ratio_high: list[float] | None = None
    cell_length_low: list[float] | None = None
    cell_length_high: list[float] | None = None
    nominal_tick_true: list[float] | None = None
    diagnostics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind,
            "n_ticks": self.n_ticks,
            "n_cells": self.n_cells,
            "pixels": self.pixels,
            "cell_widths": self.cell_widths,
            "change_mode": self.change_mode,
            "ratio_change_limit": self.ratio_change_limit,
            "feasible": self.feasible,
            "ratio_low": self.ratio_low,
            "ratio_high": self.ratio_high,
            "cell_length_low": self.cell_length_low,
            "cell_length_high": self.cell_length_high,
            "nominal_tick_true": self.nominal_tick_true,
            "diagnostics": self.diagnostics,
        }


def _validate_pixels(pixels: Sequence[float]) -> tuple[float, ...]:
    try:
        p = tuple(float(x) for x in pixels)
    except (TypeError, ValueError) as exc:
        raise InvalidCalibrationData("pixel coordinates must be numeric") from exc
    if len(p) < 2:
        raise InvalidCalibrationData("at least two ordered tick pixels are required")
    if any(not math.isfinite(x) for x in p):
        raise InvalidCalibrationData("pixel coordinates must be finite")
    for i in range(1, len(p)):
        if p[i] <= p[i - 1]:
            raise InvalidCalibrationData(
                "tick pixel coordinates must be strictly increasing; "
                f"got p[{i - 1}]={p[i - 1]} >= p[{i}]={p[i]}"
            )
    return p


def _validate_intervals(
    intervals: Sequence[Sequence[float]], count: int, *, positive: bool = False
) -> tuple[tuple[float, float], ...]:
    if len(intervals) != count:
        raise InvalidCalibrationData(
            f"expected {count} intervals, got {len(intervals)}"
        )
    out: list[tuple[float, float]] = []
    for i, iv in enumerate(intervals):
        try:
            lo, hi = float(iv[0]), float(iv[1])
        except (TypeError, ValueError, IndexError) as exc:
            raise InvalidCalibrationData(
                f"interval {i} must be a (low, high) pair"
            ) from exc
        if not (math.isfinite(lo) and math.isfinite(hi)):
            raise InvalidCalibrationData(f"interval {i} endpoints must be finite")
        if lo > hi:
            raise InvalidCalibrationData(f"interval {i}: low {lo} > high {hi}")
        if positive and lo <= 0.0:
            raise InvalidCalibrationData(
                f"cell interval {i} low must be strictly positive, got {lo}"
            )
        out.append((lo, hi))
    return tuple(out)


def _validate_cap(limit, mode: str) -> float | None:
    if mode not in ("absolute", "relative"):
        raise InvalidCalibrationData(
            f"change_mode must be 'absolute' or 'relative', got {mode!r}"
        )
    if limit is None:
        return None
    cap = float(limit)
    if not math.isfinite(cap) or cap < 0.0:
        raise InvalidCalibrationData(
            "ratio_change_limit must be a finite non-negative number or None"
        )
    return cap


def tick_constraint_matrices(
    pixels: Sequence[float],
    tick_lo: Sequence[float],
    tick_hi: Sequence[float],
    change_limit: float | None,
    change_mode: str,
) -> tuple[list[list[float]], list[float], list[tuple[float, float]]]:
    """Build the LP constraint system for the tick-coordinate formulation.

    Variables are the unknown true knot coordinates ``T_k`` with
    ``tick_lo[k] <= T_k <= tick_hi[k]``.  Constraints:

    * monotone ruler mapping ``T_{i+1} - T_i >= 0``;
    * the adjacent stretch-ratio change cap, where
      ``r_i = (T_{i+1} - T_i) / w_i`` and ``w_i = p[i+1]-p[i]``.

    Returns ``(A_ub, b_ub, bounds)`` for :func:`solve_lp_min`.
    """
    p = tuple(float(x) for x in pixels)
    n_ticks = len(p)
    n_cells = n_ticks - 1
    widths = [p[i + 1] - p[i] for i in range(n_cells)]
    bounds = [(float(tick_lo[k]), float(tick_hi[k])) for k in range(n_ticks)]

    A: list[list[float]] = []
    b: list[float] = []
    # Monotone mapping: T_i - T_{i+1} <= 0.
    for i in range(n_cells):
        row = [0.0] * n_ticks
        row[i] = 1.0
        row[i + 1] = -1.0
        A.append(row)
        b.append(0.0)

    if change_limit is not None:
        cap = float(change_limit)
        q = 1.0 + cap
        for i in range(n_cells - 1):
            a = 1.0 / widths[i]        # coefficient scale of r_i
            c = 1.0 / widths[i + 1]     # coefficient scale of r_{i+1}
            if change_mode == "absolute":
                # delta = r_{i+1} - r_i
                #       = T_{i+2}/w_{i+1} - T_{i+1}/w_{i+1}
                #         - T_{i+1}/w_i + T_i/w_i
                delta = [0.0] * n_ticks
                delta[i] += a
                delta[i + 1] += -(a + c)
                delta[i + 2] += c
                A.append(delta)
                b.append(cap)          # r_{i+1} - r_i <= cap
                A.append([-v for v in delta])
                b.append(cap)          # r_i - r_{i+1} <= cap
            else:
                # r_{i+1} <= q * r_i  <=>  r_{i+1} - q r_i <= 0
                row_forward = [0.0] * n_ticks
                row_forward[i] += q * a
                row_forward[i + 1] += -(c + q * a)
                row_forward[i + 2] += c
                A.append(row_forward)
                b.append(0.0)
                # r_i <= q * r_{i+1}  <=>  r_i - q r_{i+1} <= 0
                row_backward = [0.0] * n_ticks
                row_backward[i] += -a
                row_backward[i + 1] += a + q * c
                row_backward[i + 2] += -q * c
                A.append(row_backward)
                b.append(0.0)
    return A, b, bounds


class RulerCalibration:
    """A single global piecewise-linear ruler calibration for one image."""

    def __init__(self) -> None:
        # Use the classmethods; the constructor is intentionally empty-ish.
        raise RuntimeError("use RulerCalibration.from_tick_intervals / from_cell_lengths")

    # -- construction -------------------------------------------------------

    @classmethod
    def from_tick_intervals(
        cls,
        pixels: Sequence[float],
        tick_intervals: Sequence[Sequence[float]],
        *,
        ratio_change_limit: float | None = None,
        change_mode: str = "absolute",
        name: str = "ruler-calibration",
    ) -> "RulerCalibration":
        """Build from ordered ticks ``(pixel_x, true_low, true_high)`` data.

        ``tick_intervals[k]`` is the inclusive interval of the true length
        (reading/coordinate along the ruler) of tick ``k``.  The pixel
        coordinates and intervals are aligned by index and share one set of
        parameters for the whole image.
        """
        p = _validate_pixels(pixels)
        n_ticks = len(p)
        intervals = _validate_intervals(tick_intervals, n_ticks)
        cap = _validate_cap(ratio_change_limit, change_mode)

        self = cls.__new__(cls)
        self._kind = "ticks"
        self.name = name
        self.pixels = p
        self.n_ticks = n_ticks
        self.n_cells = n_ticks - 1
        self.widths = tuple(p[i + 1] - p[i] for i in range(self.n_cells))
        self.change_mode = change_mode
        self.change_limit = cap
        self.tick_lo = tuple(iv[0] for iv in intervals)
        self.tick_hi = tuple(iv[1] for iv in intervals)
        self.cell_lo = None
        self.cell_hi = None
        self._envelope = None
        self._tick_lp = self._build_tick_lp()
        self._verify_tick_feasible()
        return self

    @classmethod
    def from_cell_lengths(
        cls,
        pixels: Sequence[float],
        cell_intervals: Sequence[Sequence[float]],
        *,
        ratio_change_limit: float | None = None,
        change_mode: str = "absolute",
        name: str = "ruler-calibration",
    ) -> "RulerCalibration":
        """Build from per-cell true-length intervals.

        ``cell_intervals[i]`` is the inclusive true-length interval of the
        cell between tick ``i`` and tick ``i+1`` (length
        ``pixels[i+1]-pixels[i]`` in pixels).
        """
        p = _validate_pixels(pixels)
        n_cells = len(p) - 1
        intervals = _validate_intervals(cell_intervals, n_cells, positive=True)
        cap = _validate_cap(ratio_change_limit, change_mode)

        self = cls.__new__(cls)
        self._kind = "cells"
        self.name = name
        self.pixels = p
        self.n_ticks = len(p)
        self.n_cells = n_cells
        self.widths = tuple(p[i + 1] - p[i] for i in range(n_cells))
        self.change_mode = change_mode
        self.change_limit = cap
        self.cell_lo = tuple(iv[0] for iv in intervals)
        self.cell_hi = tuple(iv[1] for iv in intervals)
        self.tick_lo = None
        self.tick_hi = None
        self._tick_lp = None

        u = [self.cell_lo[i] / self.widths[i] for i in range(n_cells)]
        v = [self.cell_hi[i] / self.widths[i] for i in range(n_cells)]
        env = chain_ratio_envelopes(u, v, cap, change_mode)
        if not env.feasible:
            raise IncompatibleCalibration(
                env.infeasible_reason or "calibration constraints are incompatible",
                diagnostics={
                    "kind": "cells",
                    "ratio_box_low": u,
                    "ratio_box_high": v,
                    "change_limit": cap,
                    "change_mode": change_mode,
                },
            )
        self._envelope = env
        return self

    @classmethod
    def from_tick_records(
        cls,
        records: Sequence[Sequence[float]],
        *,
        ratio_change_limit: float | None = None,
        change_mode: str = "absolute",
        name: str = "ruler-calibration",
    ) -> "RulerCalibration":
        """Convenience builder for rows ``[pixel, true_low, true_high]``."""
        records = list(records)
        if not records:
            raise InvalidCalibrationData("tick records must not be empty")
        pixels = [r[0] for r in records]
        intervals = [(r[1], r[2]) for r in records]
        return cls.from_tick_intervals(
            pixels,
            intervals,
            ratio_change_limit=ratio_change_limit,
            change_mode=change_mode,
            name=name,
        )

    # -- LP construction for the tick-interval formulation ------------------

    def _build_tick_lp(self) -> tuple[list[list[float]], list[float], list[tuple[float, float]]]:
        A, b, bounds = tick_constraint_matrices(
            self.pixels,
            self.tick_lo,
            self.tick_hi,
            self.change_limit,
            self.change_mode,
        )
        return A, b, bounds

    def _verify_tick_feasible(self) -> None:
        A, b, bounds = self._tick_lp
        zero_c = [0.0] * self.n_ticks
        res = solve_lp_min(zero_c, A, b, bounds, feasibility_tol=1e-7)
        if res.status == "infeasible":
            raise IncompatibleCalibration(
                "tick true-length intervals and the adjacent stretch-ratio "
                "change cap admit no piecewise-linear calibration",
                diagnostics={
                    "kind": "ticks",
                    "tick_low": list(self.tick_lo),
                    "tick_high": list(self.tick_hi),
                    "change_limit": self.change_limit,
                    "change_mode": self.change_mode,
                    "solver": res.diagnostics,
                },
            )
        if res.status != "optimal":
            raise IncompatibleCalibration(
                f"calibration feasibility check failed: {res.status}",
                diagnostics={"solver": res.diagnostics},
            )
        self._feasibility_point = res.x

    # -- coordinate helpers -------------------------------------------------

    def _check_endpoint(self, x: float) -> float:
        try:
            xv = float(x)
        except (TypeError, ValueError) as exc:
            raise InvalidCalibrationData(f"endpoint coordinate must be numeric: {x!r}") from exc
        if not math.isfinite(xv):
            raise InvalidCalibrationData("endpoint coordinate must be finite")
        if xv < self.pixels[0] or xv > self.pixels[-1]:
            raise EndpointOutOfRange(xv, (self.pixels[0], self.pixels[-1]))
        return xv

    def _cell_fraction(self, x: float) -> tuple[int, float]:
        """Cell index and fractional position ``s in [0,1]`` for x."""
        k = bisect.bisect_right(self.pixels, x) - 1
        if k < 0:
            k = 0
        elif k >= self.n_cells:
            k = self.n_cells - 1
        s = (x - self.pixels[k]) / self.widths[k]
        if s < 0.0:
            s = 0.0
        elif s > 1.0:
            s = 1.0
        return k, s

    def interpolation_weights(self, x: float) -> list[float]:
        """Weights on the ``n_ticks`` knot true coordinates for PL at x."""
        x = self._check_endpoint(x)
        k, s = self._cell_fraction(x)
        w = [0.0] * self.n_ticks
        w[k] += 1.0 - s
        w[k + 1] += s
        return w

    def traversal_fractions(self, x1: float, x2: float) -> list[float]:
        """Fraction of each cell traversed between ordered coordinates.

        The inputs are ordered internally.  Returns ``g_i`` such that the
        true gap equals ``sum_i g_i * L_i`` where ``L_i`` is the true length
        of cell ``i``.  ``g_i >= 0`` and ``sum_i g_i == (x_hi-x_lo)/... ``
        weighted check is not uniform when widths differ; the coefficients
        ``g_i * w_i`` are the pixel traversal lengths.
        """
        a = self._check_endpoint(x1)
        b = self._check_endpoint(x2)
        lo, hi = (a, b) if a <= b else (b, a)
        ka, sa = self._cell_fraction(lo)
        kb, sb = self._cell_fraction(hi)
        g = [0.0] * self.n_cells
        if ka == kb:
            g[ka] = sb - sa
            if g[ka] < 0.0:  # pragma: no cover - ordering guarantees
                g[ka] = 0.0
        else:
            g[ka] = 1.0 - sa
            for i in range(ka + 1, kb):
                g[i] = 1.0
            g[kb] = sb
        return g

    # -- bounds -------------------------------------------------------------

    def distance_bounds(self, x1: float, x2: float) -> Bounds:
        """Shortest and longest feasible true distance between two endpoints.

        The result is the exact minimum/maximum of the piecewise-linear gap
        over **all** calibrations compatible with the intervals and the
        ratio-change cap.  Endpoints may lie in the same cell.
        """
        a = self._check_endpoint(x1)
        b = self._check_endpoint(x2)
        lo_x, hi_x = (a, b) if a <= b else (b, a)

        if self._kind == "cells":
            g = self.traversal_fractions(lo_x, hi_x)
            env: ChainEnvelope = self._envelope
            d_lo = 0.0
            d_hi = 0.0
            for i in range(self.n_cells):
                pixel_travel = g[i] * self.widths[i]
                d_lo += pixel_travel * env.ratio_low[i]
                d_hi += pixel_travel * env.ratio_high[i]
            if d_lo > d_hi:  # numerical guard
                d_lo, d_hi = d_hi, d_lo
            return Bounds(d_lo, d_hi)

        # Tick-interval formulation: joint LP over knot true coordinates.
        wx = self.interpolation_weights(lo_x)
        wy = self.interpolation_weights(hi_x)
        alpha = [wy[k] - wx[k] for k in range(self.n_ticks)]
        A, b, bounds = self._tick_lp
        res_min = solve_lp_min(alpha, A, b, bounds)
        if res_min.status != "optimal":
            raise IncompatibleCalibration(
                f"failed to derive shortest distance: {res_min.status}",
                diagnostics=res_min.diagnostics,
            )
        res_max = solve_lp_min([-v for v in alpha], A, b, bounds)
        if res_max.status != "optimal":
            raise IncompatibleCalibration(
                f"failed to derive longest distance: {res_max.status}",
                diagnostics=res_max.diagnostics,
            )
        d_lo = res_min.objective
        d_hi = -res_max.objective
        # The gap is non-negative for a monotone ruler mapping.
        d_lo = max(0.0, d_lo)
        d_hi = max(d_lo, d_hi)
        return Bounds(d_lo, d_hi)

    def endpoint_offset_bounds(self, x: float) -> Bounds:
        """Bounds on the true offset from tick 0 to endpoint ``x``.

        This is the calibrated "界值" for a single end measured relative to
        the first tick.  For the tick-interval formulation the absolute true
        coordinate bounds are available via :meth:`endpoint_coordinate_bounds`.
        """
        x = self._check_endpoint(x)
        k, s = self._cell_fraction(x)
        if self._kind == "cells":
            env = self._envelope
            lo = 0.0
            hi = 0.0
            for i in range(k):
                lo += self.widths[i] * env.ratio_low[i]
                hi += self.widths[i] * env.ratio_high[i]
            lo += s * self.widths[k] * env.ratio_low[k]
            hi += s * self.widths[k] * env.ratio_high[k]
            return Bounds(lo, hi)

        w = self.interpolation_weights(x)
        A, b, bounds = self._tick_lp
        r_lo = solve_lp_min(w, A, b, bounds)
        r_hi = solve_lp_min([-v for v in w], A, b, bounds)
        if r_lo.status != "optimal" or r_hi.status != "optimal":
            raise IncompatibleCalibration("endpoint bound LP failed")
        return Bounds(r_lo.objective, -r_hi.objective)

    def endpoint_coordinate_bounds(self, x: float) -> Bounds:
        """Absolute true-coordinate bounds at ``x`` (tick formulation only)."""
        if self._kind != "ticks":
            raise InvalidCalibrationData(
                "absolute endpoint coordinates require tick true-coordinate "
                "intervals; use endpoint_offset_bounds for cell-length data"
            )
        return self.endpoint_offset_bounds(x)

    def ratio_bounds(self) -> tuple[list[float], list[float]]:
        """Per-cell feasible stretch-ratio envelopes ``(r_low, r_high)``."""
        if self._kind == "cells":
            return list(self._envelope.ratio_low), list(self._envelope.ratio_high)
        lows: list[float] = []
        highs: list[float] = []
        A, b, bounds = self._tick_lp
        for i in range(self.n_cells):
            c = [0.0] * self.n_ticks
            c[i] = -1.0 / self.widths[i]
            c[i + 1] = 1.0 / self.widths[i]
            r_lo = solve_lp_min(c, A, b, bounds)
            r_hi = solve_lp_min([-v for v in c], A, b, bounds)
            if r_lo.status != "optimal" or r_hi.status != "optimal":
                raise IncompatibleCalibration("ratio envelope LP failed")
            lows.append(r_lo.objective)
            highs.append(-r_hi.objective)
        return lows, highs

    def nominal_distance(self, x1: float, x2: float) -> float:
        """Distance under midpoint (nominal) interval values."""
        a = self._check_endpoint(x1)
        b = self._check_endpoint(x2)
        lo_x, hi_x = (a, b) if a <= b else (b, a)
        if self._kind == "cells":
            g = self.traversal_fractions(lo_x, hi_x)
            return sum(
                g[i] * 0.5 * (self.cell_lo[i] + self.cell_hi[i])
                for i in range(self.n_cells)
            )
        nominal = [0.5 * (self.tick_lo[k] + self.tick_hi[k]) for k in range(self.n_ticks)]
        wx = self.interpolation_weights(lo_x)
        wy = self.interpolation_weights(hi_x)
        fx = sum(wx[k] * nominal[k] for k in range(self.n_ticks))
        fy = sum(wy[k] * nominal[k] for k in range(self.n_ticks))
        return fy - fx

    def report(self) -> CalibrationReport:
        if self._kind == "cells":
            env = self._envelope
            return CalibrationReport(
                name=self.name,
                kind="cell-length intervals",
                n_ticks=self.n_ticks,
                n_cells=self.n_cells,
                pixels=list(self.pixels),
                cell_widths=list(self.widths),
                change_mode=self.change_mode,
                ratio_change_limit=self.change_limit,
                feasible=env.feasible,
                ratio_low=list(env.ratio_low),
                ratio_high=list(env.ratio_high),
                cell_length_low=[self.widths[i] * env.ratio_low[i] for i in range(self.n_cells)],
                cell_length_high=[self.widths[i] * env.ratio_high[i] for i in range(self.n_cells)],
                nominal_tick_true=None,
                diagnostics={
                    "max_cap_violation_low": env.max_abs_cap_violation_low,
                    "max_cap_violation_high": env.max_abs_cap_violation_high,
                },
            )
        nominal = [0.5 * (self.tick_lo[k] + self.tick_hi[k]) for k in range(self.n_ticks)]
        r_low, r_high = self.ratio_bounds()
        return CalibrationReport(
            name=self.name,
            kind="tick true-coordinate intervals",
            n_ticks=self.n_ticks,
            n_cells=self.n_cells,
            pixels=list(self.pixels),
            cell_widths=list(self.widths),
            change_mode=self.change_mode,
            ratio_change_limit=self.change_limit,
            feasible=True,
            ratio_low=r_low,
            ratio_high=r_high,
            cell_length_low=[
                self.tick_lo[i + 1] - self.tick_hi[i] for i in range(self.n_cells)
            ],
            cell_length_high=[
                self.tick_hi[i + 1] - self.tick_lo[i] for i in range(self.n_cells)
            ],
            nominal_tick_true=nominal,
            diagnostics={"feasibility_point": self._feasibility_point},
        )

    def suggest_absolute_cap(self, true_nominal: Sequence[float]) -> float:
        """Suggest an absolute cap from nominal tick true coordinates.

        Returns the largest adjacent-cell nominal ratio change (in
        true-length per pixel).  A calibration cap should be at least this
        value (plus any engineering margin) for the nominal data to be
        compatible; the caller decides the margin.
        """
        t = [float(v) for v in true_nominal]
        if len(t) != self.n_ticks:
            raise InvalidCalibrationData(
                f"expected {self.n_ticks} nominal true values, got {len(t)}"
            )
        ratios = [(t[i + 1] - t[i]) / self.widths[i] for i in range(self.n_cells)]
        return max(
            (abs(ratios[i + 1] - ratios[i]) for i in range(self.n_cells - 1)),
            default=0.0,
        )
