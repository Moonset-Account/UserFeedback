"""Helpers for building puzzles from plain data and replaying explanations."""

from __future__ import annotations

from fractions import Fraction
from typing import Any, Iterable, Mapping

from .model import (
    DOMAIN_HIGH,
    DOMAIN_LOW,
    ExposureModelError,
    Observation,
    ParameterChoice,
    Puzzle,
)
from .rounding import ROUNDING_RULES, clamp, round_value


def candidate_grid(
    gains: Iterable[Any],
    biases: Iterable[Any],
) -> tuple[ParameterChoice, ...]:
    """Return the cross product of finite gain and bias candidates."""

    return tuple(
        ParameterChoice(gain=gain, bias=bias) for gain in gains for bias in biases
    )


def parse_number(value: Any) -> Any:
    """Accept a JSON number or an exact rational string such as ``"1/3"``."""

    if isinstance(value, str):
        if "/" in value:
            numerator, _, denominator = value.partition("/")
            try:
                numerator_int = int(numerator)
                denominator_int = int(denominator)
            except ValueError as exc:
                raise ExposureModelError(
                    f"invalid rational {value!r}: {exc}"
                ) from exc
            if denominator_int == 0:
                raise ExposureModelError(
                    f"rational candidate {value!r} has a zero denominator"
                )
            return Fraction(numerator_int, denominator_int)
        try:
            return int(value)
        except ValueError as exc:
            raise ExposureModelError(
                f"invalid number {value!r}: {exc}"
            ) from exc
    if isinstance(value, float):
        # Route floats through their exact decimal text so 0.1 means 1/10
        # rather than the nearest binary fraction.
        try:
            return Fraction(str(value))
        except (ValueError, ZeroDivisionError) as exc:
            raise ExposureModelError(
                f"invalid numeric value {value!r}: {exc}"
            ) from exc
    if isinstance(value, (int, Fraction)):
        return value
    raise ExposureModelError(
        f"gain/bias must be a number or rational string, got {value!r}"
    )


def _raw_group_candidates(name: str, spec: Mapping[str, Any]):
    if not isinstance(spec, Mapping):
        raise ExposureModelError(f"group {name!r} specification must be an object")
    if "candidates" in spec:
        pairs = []
        for entry in spec["candidates"]:
            if isinstance(entry, Mapping):
                if "gain" not in entry:
                    raise ExposureModelError(
                        f"candidate of group {name!r} misses 'gain': {entry!r}"
                    )
                pairs.append((entry["gain"], entry.get("bias", 0)))
            elif isinstance(entry, (list, tuple)):
                if len(entry) != 2:
                    raise ExposureModelError(
                        f"candidate of group {name!r} must be [gain, bias], "
                        f"got {entry!r}"
                    )
                pairs.append((entry[0], entry[1]))
            else:
                raise ExposureModelError(
                    f"candidate of group {name!r} must be an object or a "
                    f"[gain, bias] pair, got {entry!r}"
                )
        return pairs
    if "gains" in spec and "biases" in spec:
        gains = spec["gains"]
        biases = spec["biases"]
        if not isinstance(gains, (list, tuple)) or not isinstance(
            biases, (list, tuple)
        ):
            raise ExposureModelError(
                f"'gains' and 'biases' of group {name!r} must be arrays"
            )
        return [(gain, bias) for gain in gains for bias in biases]
    raise ExposureModelError(
        f"group {name!r} needs 'candidates', or both 'gains' and 'biases'"
    )


def _strict_int(value: Any, label: str) -> int:
    """Accept only a genuine JSON integer (no floats, no numeric strings)."""

    if isinstance(value, bool) or not isinstance(value, int):
        raise ExposureModelError(f"{label} must be an integer, got {value!r}")
    return value


def puzzle_from_dict(data: Mapping[str, Any]) -> Puzzle:
    """Build a :class:`Puzzle` from plain Python data (e.g. parsed JSON).

    Expected shape::

        {
          "groups": {
            "left": {"candidates": [[1, 0], [1, 1]]},
            "right": {"gains": [1, 2], "biases": [0, -498]}
          },
          "observations": [
            {"cell": "r1c1", "group": "left", "value": 1200}
          ],
          "known_originals": {"cal-1": 3141},
          "pairs": [["p", "q"]],
          "rounding": "half_up",
          "black": 16,
          "white": 4080,
          "original_domain": [0, 4095]
        }

    Gain and bias may also be given as exact rational strings such as
    ``"1/3"``.
    """

    if not isinstance(data, Mapping):
        raise ExposureModelError("request must be a JSON object")
    raw_groups = data.get("groups", {})
    if not isinstance(raw_groups, Mapping):
        raise ExposureModelError("'groups' must be an object")
    groups: dict[str, tuple[ParameterChoice, ...]] = {}
    for name, spec in raw_groups.items():
        if not isinstance(name, str) or not name:
            raise ExposureModelError("group names must be non-empty strings")
        pairs = _raw_group_candidates(name, spec)
        groups[name] = tuple(
            ParameterChoice(gain=parse_number(gain), bias=parse_number(bias))
            for gain, bias in pairs
        )

    raw_obs = data.get("observations", [])
    if not isinstance(raw_obs, list):
        raise ExposureModelError("'observations' must be an array")
    observations = []
    for item in raw_obs:
        if not isinstance(item, Mapping):
            raise ExposureModelError(f"observation must be an object: {item!r}")
        try:
            observations.append(
                Observation(
                    cell=item["cell"],
                    group=item["group"],
                    value=_strict_int(item["value"], "observation value"),
                )
            )
        except KeyError as exc:
            raise ExposureModelError(
                f"observation misses field {exc.args[0]!r}: {item!r}"
            ) from exc

    raw_pairs = data.get("pairs", [])
    if not isinstance(raw_pairs, list):
        raise ExposureModelError("'pairs' must be an array")
    pairs = []
    for pair in raw_pairs:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ExposureModelError(
                f"pixel pair must be a two-element array: {pair!r}"
            )
        pairs.append((pair[0], pair[1]))

    raw_known = data.get("known_originals", {})
    if not isinstance(raw_known, Mapping):
        raise ExposureModelError("'known_originals' must be an object")
    known = {
        str(cell): _strict_int(value, f"known original of cell {cell!r}")
        for cell, value in raw_known.items()
    }

    domain = data.get("original_domain", [DOMAIN_LOW, DOMAIN_HIGH])
    if not isinstance(domain, (list, tuple)) or len(domain) != 2:
        raise ExposureModelError("'original_domain' must be [low, high]")
    domain_low = _strict_int(domain[0], "original_domain[0]")
    domain_high = _strict_int(domain[1], "original_domain[1]")

    rounding = data.get("rounding", "half_up")
    if rounding not in ROUNDING_RULES:
        raise ExposureModelError(
            f"unknown rounding rule {rounding!r}; expected one of "
            f"{ROUNDING_RULES}"
        )

    return Puzzle(
        groups=groups,
        observations=observations,
        pairs=pairs,
        rounding=rounding,
        black=_strict_int(data.get("black", 0), "black"),
        white=_strict_int(data.get("white", DOMAIN_HIGH), "white"),
        known_originals=known,
        domain_low=domain_low,
        domain_high=domain_high,
    )


def render(choice: ParameterChoice, original: int, puzzle: Puzzle) -> int:
    """The exact reading ``choice`` produces for one original in ``puzzle``."""

    raw = round_value(choice.apply(original), puzzle.rounding)
    return clamp(raw, puzzle.black, puzzle.white)


def readings_for(
    puzzle: Puzzle,
    parameters: Mapping[str, ParameterChoice],
    originals: Mapping[str, int],
) -> list[tuple[str, str, int]]:
    """Recompute every recorded observation from a proposed explanation."""

    return [
        (
            obs.cell,
            obs.group,
            render(parameters[obs.group], originals[obs.cell], puzzle),
        )
        for obs in puzzle.observations
    ]


def verify_solution(
    puzzle: Puzzle,
    parameters: Mapping[str, ParameterChoice],
    originals: Mapping[str, int],
) -> tuple[bool, list[str]]:
    """Check a proposed explanation independently of the solver.

    Returns ``(ok, problems)``; every problem is a human-readable sentence.
    """

    problems: list[str] = []
    for name, choices in puzzle.groups.items():
        if name not in parameters:
            problems.append(f"no parameter choice for group {name!r}")
            continue
        if parameters[name] not in choices:
            problems.append(
                f"chosen pair for group {name!r} is not among its candidates: "
                f"{parameters[name].describe()}"
            )
    for cell in puzzle.cells():
        if cell not in originals:
            problems.append(f"no original value for cell {cell!r}")
            continue
        original = originals[cell]
        if not isinstance(original, int) or isinstance(original, bool):
            problems.append(f"original of cell {cell!r} is not an int")
            continue
        if not puzzle.domain_low <= original <= puzzle.domain_high:
            problems.append(
                f"original {original} of cell {cell!r} outside "
                f"[{puzzle.domain_low}, {puzzle.domain_high}]"
            )
    valid_original = {
        cell: value
        for cell, value in originals.items()
        if isinstance(value, int)
        and not isinstance(value, bool)
        and puzzle.domain_low <= value <= puzzle.domain_high
    }
    for obs in puzzle.observations:
        if obs.group not in parameters or obs.cell not in valid_original:
            continue
        produced = render(parameters[obs.group], valid_original[obs.cell], puzzle)
        if produced != obs.value:
            problems.append(
                f"cell {obs.cell!r} group {obs.group!r}: produced {produced}, "
                f"recorded {obs.value}"
            )
    for cell, value in puzzle.known_originals.items():
        if originals.get(cell) != value:
            problems.append(
                f"known original of cell {cell!r} is {value}, explanation "
                f"says {originals.get(cell)!r}"
            )
    return (not problems, problems)


def solution_satisfies(puzzle: Puzzle, solution) -> bool:
    ok, _problems = verify_solution(
        puzzle, solution.parameters, solution.originals
    )
    return ok


def verify_pair_witness(
    puzzle: Puzzle, pair_result, want_equal: bool
) -> tuple[bool, list[str]]:
    """Check that a pair verdict witness really is a valid explanation.

    ``want_equal`` selects the equal or the differing witness.  Besides
    replaying every observation, the check confirms the requested relation
    between the two pending cells.
    """

    witness = (
        pair_result.equal_witness if want_equal else pair_result.differ_witness
    )
    label = "equal" if want_equal else "differing"
    if witness is None:
        return False, [f"pair has no {label} witness"]
    ok, problems = verify_solution(
        puzzle, witness.parameters, witness.originals
    )
    value_a = witness.originals[pair_result.cell_a]
    value_b = witness.originals[pair_result.cell_b]
    if want_equal and value_a != value_b:
        problems.append(
            f"equal witness has {value_a} != {value_b} for "
            f"{(pair_result.cell_a, pair_result.cell_b)!r}"
        )
    if not want_equal and value_a == value_b:
        problems.append(
            f"differing witness has {value_a} == {value_b} for "
            f"{(pair_result.cell_a, pair_result.cell_b)!r}"
        )
    return (not problems, problems)
