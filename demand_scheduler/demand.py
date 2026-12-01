"""Three-segment demand windows.

The demand (需量) charge is the maximum *average* grid draw over every window
of three consecutive sampling segments whose **end** lies inside the planning
horizon.  The two segments immediately before the horizon are known existing
meter draws and are prepended to the series, so the first two windows that end
in the horizon already include them::

    pre_draws = [g_{-2}, g_{-1}]          # oldest first
    windows ending at planning segment e:
        e = 0 -> mean(g_{-2}, g_{-1}, g_0)
        e = 1 -> mean(g_{-1}, g_0,   g_1)
        e = 2 -> mean(g_0,   g_1,   g_2)
        ...
        e = T-1 -> mean(g_{T-3}, g_{T-2}, g_{T-1})

The maximum is billed exactly once (one demand charge), never summed.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Sequence

from .numerics import F


WINDOW_LENGTH = 3
PRE_SEGMENTS = WINDOW_LENGTH - 1  # the two segments before the start


@dataclass(frozen=True)
class WindowReport:
    """One three-segment window."""

    end_segment: int  # planning index of the window end, 0..T-1
    indices: tuple[int, ...]  # labels: negative = pre-horizon segments
    values: tuple[Fraction, ...]
    average: Fraction


def window_reports(
    grid_draws: Sequence[Fraction | int | str],
    pre_draws: Sequence[Fraction | int | str],
    window: int = WINDOW_LENGTH,
) -> list[WindowReport]:
    """Compute all windows ending within the planning period.

    ``grid_draws[t]`` is the meter energy draw of planning segment ``t``;
    ``pre_draws`` must have ``window - 1`` entries ordered oldest to newest
    (the two segments before the start for the fixed 3-segment window).
    """
    draws = [F(x) for x in grid_draws]
    pre = [F(x) for x in pre_draws]
    if window != WINDOW_LENGTH:
        raise ValueError("this library implements the fixed 3-segment demand window")
    if len(pre) != window - 1:
        raise ValueError(f"pre_draws must contain {window - 1} values")
    T = len(draws)
    if T == 0:
        return []

    # Full chronological series: pre segments labelled -(window-1)..-1, then
    # planning segments labelled 0..T-1.
    series = list(pre) + list(draws)
    labels = list(range(-(window - 1), 0)) + list(range(T))
    reports: list[WindowReport] = []
    for e in range(T):
        start = e  # see module docstring: series offset of window start
        vals = tuple(series[start : start + window])
        labs = tuple(labels[start : start + window])
        avg = sum(vals, Fraction(0)) / window
        reports.append(WindowReport(end_segment=e, indices=labs, values=vals, average=avg))
    return reports


def demand_peak(
    grid_draws: Sequence[Fraction | int | str],
    pre_draws: Sequence[Fraction | int | str],
    window: int = WINDOW_LENGTH,
) -> tuple[Fraction, list[WindowReport]]:
    """Return ``(maximum window average, all window reports)``."""
    reports = window_reports(grid_draws, pre_draws, window)
    if not reports:
        return Fraction(0), []
    peak = max(r.average for r in reports)
    return peak, reports


def demand_charge(
    grid_draws: Sequence[Fraction | int | str],
    pre_draws: Sequence[Fraction | int | str],
    demand_price: Fraction | int | str,
    segment_hours: Fraction | int | str = 1,
) -> tuple[Fraction, Fraction, list[WindowReport]]:
    """Compute the single demand charge.

    Returns ``(charge, peak_mean_energy_per_segment, reports)``.  With energy
    in kWh per segment and ``segment_hours`` hours per segment, the peak
    average power is ``peak_mean / segment_hours`` kW and the charge is
    ``demand_price * peak_power``.
    """
    peak_mean, reports = demand_peak(grid_draws, pre_draws)
    rate = F(demand_price) / F(segment_hours)
    return rate * peak_mean, peak_mean, reports
