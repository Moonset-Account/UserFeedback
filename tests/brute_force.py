"""Independent brute-force reference for the exposure judgement problem.

This module deliberately avoids the solver's bit-set machinery and the
library's rounding helper.  It re-derives the rounding semantics from the
definition with explicit :class:`fractions.Fraction` arithmetic, then answers
the same questions by direct enumeration.  Tests compare the library against
this reference on randomly generated inputs.
"""

from __future__ import annotations

import itertools
from fractions import Fraction


def ref_round(value: Fraction, rule: str) -> int:
    """Round an exact rational using an independent implementation.

    The formulas are written from the mathematical definitions using
    ``Fraction`` arithmetic only; they do not reuse the library's code paths.
    """

    if not isinstance(value, Fraction):
        value = Fraction(value)

    def floor_of(fraction: Fraction) -> int:
        return fraction.numerator // fraction.denominator

    def ceil_of(fraction: Fraction) -> int:
        return -((-fraction.numerator) // fraction.denominator)

    if rule == "floor":
        return floor_of(value)
    if rule == "ceil":
        return ceil_of(value)
    if rule == "truncate":
        return int(value)  # Fraction.__int__ truncates toward zero
    if rule == "half_up":
        # Nearest integer, ties toward +infinity == floor(v + 1/2).
        return floor_of(value + Fraction(1, 2))
    if rule == "half_down":
        # Nearest integer, ties toward -infinity == ceil(v - 1/2).
        return ceil_of(value - Fraction(1, 2))
    if rule == "half_even":
        lower = floor_of(value)
        remainder = value - lower
        if remainder < Fraction(1, 2):
            return lower
        if remainder > Fraction(1, 2):
            return lower + 1
        return lower if lower % 2 == 0 else lower + 1
    raise ValueError(rule)


def ref_render(gain: Fraction, bias: Fraction, x: int, rounding: str,
               black: int, white: int) -> int:
    raw = ref_round(gain * x + bias, rounding)
    return max(black, min(white, raw))


def ref_assignments(puzzle):
    """Return the list of consistent assignments with per-cell value lists."""

    names = list(puzzle.groups)
    choices = [puzzle.groups[name] for name in names]
    consistent = []
    for combo in itertools.product(*[range(len(list_of)) for list_of in choices]):
        params = {name: choices[i][combo[i]] for i, name in enumerate(names)}
        feasible = {}
        ok = True
        for cell in puzzle.cells():
            readings = puzzle.readings_of(cell)
            allowed = []
            known = puzzle.known_originals.get(cell)
            for x in range(puzzle.domain_low, puzzle.domain_high + 1):
                if known is not None and x != known:
                    continue
                if all(
                    ref_render(
                        params[group].gain,
                        params[group].bias,
                        x,
                        puzzle.rounding,
                        puzzle.black,
                        puzzle.white,
                    )
                    == value
                    for group, value in readings.items()
                ):
                    allowed.append(x)
            if not allowed:
                ok = False
                break
            feasible[cell] = allowed
        if ok:
            consistent.append(feasible)
    return consistent


def ref_verdicts(puzzle):
    """Return ``{pair: verdict}`` computed directly from the definition."""

    consistent = ref_assignments(puzzle)
    if not consistent:
        return None
    result = {}
    for cell_a, cell_b in puzzle.pairs:
        equal = False
        differ = False
        for feasible in consistent:
            values_a = feasible[cell_a]
            values_b = feasible[cell_b]
            if set(values_a) & set(values_b):
                equal = True
            if any(a != b for a in values_a for b in values_b):
                differ = True
        if equal and differ:
            result[(cell_a, cell_b)] = "both_possible"
        elif equal:
            result[(cell_a, cell_b)] = "must_same"
        elif differ:
            result[(cell_a, cell_b)] = "must_differ"
        else:  # pragma: no cover - cannot happen for consistent input
            raise AssertionError("pair has neither relation")
    return result


def ref_subset_satisfiable(puzzle, observations, known):
    """Direct satisfiability check for a subset of the request."""

    names = [name for name in puzzle.groups
             if any(obs.group == name for obs in observations)]
    if not observations:
        return True
    cells = {obs.cell for obs in observations}
    for combo in itertools.product(
        *[range(len(puzzle.groups[name])) for name in names]
    ):
        params = {
            name: puzzle.groups[name][combo[i]] for i, name in enumerate(names)
        }
        ok = True
        for cell in cells:
            readings = [obs for obs in observations if obs.cell == cell]
            known_value = known.get(cell)
            feasible = False
            for x in range(puzzle.domain_low, puzzle.domain_high + 1):
                if known_value is not None and x != known_value:
                    continue
                if all(
                    ref_render(
                        params[obs.group].gain,
                        params[obs.group].bias,
                        x,
                        puzzle.rounding,
                        puzzle.black,
                        puzzle.white,
                    )
                    == obs.value
                    for obs in readings
                ):
                    feasible = True
                    break
            if not feasible:
                ok = False
                break
        if ok:
            return True
    return False
