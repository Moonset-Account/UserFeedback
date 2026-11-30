"""Exact solver for the two-exposure review problem.

Formulation
-----------
A *parameter assignment* picks one candidate ``(gain, bias)`` pair for every
exposure group.  The candidate lists are finite, so the assignments are finite
too, and the library enumerates them by backtracking search.

For a fixed assignment, groups no longer interact: every cell can be explained
independently.  The originals available to cell ``c`` are

    S(c) = {x in domain : for every recorded reading (group, value)
                           clamp(round(a_g * x + b_g), black, white) == value}

restricted to the known original when the request supplies one.  An
assignment is *calibration-consistent* iff every observed cell has a non-empty
``S(c)``; the solver keeps **all** such assignments.

Pair verdicts are then quantified over the retained assignments:

* ``must_same``     -- some assignment allows ``x_p == x_q``, and no
                       assignment allows ``x_p != x_q``;
* ``must_differ``   -- some assignment allows ``x_p != x_q``, and no
                       assignment allows ``x_p == x_q``;
* ``both_possible`` -- each relation is allowed by at least one assignment
                       (possibly different ones).  This is the ambiguity a
                       reviewer must be told about, and it can happen even
                       when several parameter assignments survive.

If no assignment is consistent, the request has no explanation at all.  The
solver then reports an irreducible set of observations that already has no
explanation, together with a replayable request that reproduces it exactly.

Implementation notes
--------------------
* Original-value sets are Python integers used as bit sets over
  ``[domain_low, domain_high]``; intersection and emptiness are bit
  operations.
* All arithmetic is exact; :class:`fractions.Fraction` is used inside the
  rounding helper, never binary floating point.
* Search prunes a branch as soon as a cell's set empties, and orders the
  groups so that overlapping cells are fixed early.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Mapping, Sequence
from .model import ExposureModelError, Observation, ParameterChoice, Puzzle
from .rounding import clamp, round_value

MUST_SAME = "must_same"
MUST_DIFFER = "must_differ"
BOTH_POSSIBLE = "both_possible"

VERDICTS: tuple[str, ...] = (MUST_SAME, MUST_DIFFER, BOTH_POSSIBLE)

#: Default ceiling on enumerated parameter assignments.  The search is a
#: complete backtracker, so the ceiling only protects against accidentally
#: enormous candidate grids.
MAX_ASSIGNMENTS = 500_000


class TooManyAssignments(ExposureModelError):
    """Raised when the candidate lists imply an unmanageably large search."""


# ---------------------------------------------------------------------------
# result objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Solution:
    """A fully consistent explanation: one pair per group, one original per cell."""

    parameters: Mapping[str, ParameterChoice]
    originals: Mapping[str, int]

    def as_dict(self) -> dict:
        return {
            "parameters": {
                name: {
                    "gain": _json_number(choice.gain),
                    "bias": _json_number(choice.bias),
                }
                for name, choice in self.parameters.items()
            },
            "originals": dict(self.originals),
        }


@dataclass(frozen=True)
class PairResult:
    """Verdict for one pending pixel pair."""

    cell_a: str
    cell_b: str
    verdict: str
    equal_possible: bool
    differ_possible: bool
    equal_witness: Solution | None = None
    differ_witness: Solution | None = None

    def summary(self, include_witnesses: bool = True) -> dict:
        result = {
            "cells": [self.cell_a, self.cell_b],
            "verdict": self.verdict,
            "equal_possible": self.equal_possible,
            "differ_possible": self.differ_possible,
        }
        if include_witnesses:
            if self.equal_witness is not None:
                result["equal_witness"] = self.equal_witness.as_dict()
            if self.differ_witness is not None:
                result["differ_witness"] = self.differ_witness.as_dict()
        return result


@dataclass(frozen=True)
class ConflictCore:
    """A small, replayable set of observations that has no explanation.

    The set is irreducible with respect to deleting whole observations:
    dropping any single one makes the remainder satisfiable.  Known originals
    of cells that stay are kept because they take part in the conflict.
    """

    observations: tuple[tuple[str, str, int], ...]
    known_originals: Mapping[str, int]
    groups: Mapping[str, tuple[ParameterChoice, ...]]
    rounding: str
    black: int
    white: int
    domain_low: int
    domain_high: int

    def to_request(self) -> dict:
        """Return a JSON request that reproduces exactly this core."""

        return {
            "groups": {
                name: {
                    "candidates": [
                        [_json_number(choice.gain), _json_number(choice.bias)]
                        for choice in choices
                    ]
                }
                for name, choices in self.groups.items()
            },
            "observations": [
                {"cell": cell, "group": group, "value": value}
                for cell, group, value in self.observations
            ],
            "known_originals": dict(self.known_originals),
            "pairs": [],
            "rounding": self.rounding,
            "black": self.black,
            "white": self.white,
            "original_domain": [self.domain_low, self.domain_high],
        }

    def to_puzzle(self) -> Puzzle:
        from .loading import puzzle_from_dict

        return puzzle_from_dict(self.to_request())

    def summary(self) -> dict:
        return {
            "observations": [
                {"cell": cell, "group": group, "value": value}
                for cell, group, value in self.observations
            ],
            "known_originals": dict(self.known_originals),
            "groups": {
                name: [choice.describe() for choice in choices]
                for name, choices in self.groups.items()
            },
            "replay_request": self.to_request(),
        }


@dataclass(frozen=True)
class Report:
    """Complete answer for one review request."""

    satisfiable: bool
    pairs: tuple[PairResult, ...]
    assignments: tuple[Mapping[str, ParameterChoice], ...]
    sample: Solution | None = None
    conflict: ConflictCore | None = None

    def verdict_for(self, cell_a: str, cell_b: str) -> str:
        for pair in self.pairs:
            if pair.cell_a == cell_a and pair.cell_b == cell_b:
                return pair.verdict
        raise KeyError((cell_a, cell_b))

    def summary(
        self,
        include_witnesses: bool = True,
        include_assignments: bool = True,
    ) -> dict:
        """Return a JSON-serialisable report.

        ``include_assignments=False`` keeps only the *count* of retained
        parameter assignments, which matters when thousands survive.
        """

        result: dict = {
            "satisfiable": self.satisfiable,
            "consistent_parameter_assignments": len(self.assignments),
            "pairs": [
                pair.summary(include_witnesses=include_witnesses)
                for pair in self.pairs
            ],
        }
        if self.assignments and include_assignments:
            result["retained_assignments"] = [
                {
                    name: {
                        "gain": _json_number(choice.gain),
                        "bias": _json_number(choice.bias),
                    }
                    for name, choice in assignment.items()
                }
                for assignment in self.assignments
            ]
        if self.sample is not None and include_witnesses:
            result["sample"] = self.sample.as_dict()
        if self.conflict is not None:
            result["conflict"] = self.conflict.summary()
        return result


def _json_number(value) -> object:
    """Render an exact Fraction as an int when possible, else "n/d"."""

    denominator = getattr(value, "denominator", 1)
    if denominator == 1:
        return int(value)
    return f"{value.numerator}/{value.denominator}"


# ---------------------------------------------------------------------------
# bit-set helpers
# ---------------------------------------------------------------------------


def _min_bit(mask: int) -> int:
    """Smallest member of a non-empty bit set."""

    return (mask & -mask).bit_length() - 1


# ---------------------------------------------------------------------------
# solver
# ---------------------------------------------------------------------------


class Judge:
    """Answers review questions for one sealed negative."""

    def __init__(self, puzzle: Puzzle, max_assignments: int = MAX_ASSIGNMENTS):
        if not isinstance(max_assignments, int) or max_assignments < 1:
            raise ValueError("max_assignments must be a positive int")
        self.puzzle = puzzle
        self.max_assignments = max_assignments
        self.group_names = list(puzzle.groups)

        self._domain_mask = 0
        for value in range(puzzle.domain_low, puzzle.domain_high + 1):
            self._domain_mask |= 1 << value
        self._kernel_cache: dict[tuple[str, int], dict[int, int]] = {}
        self._cell_readings = [
            (cell, tuple(puzzle.readings_of(cell).items()))
            for cell in puzzle.cells()
        ]
        self._search_order = self._order_groups()

    # -- kernels --------------------------------------------------------
    def _images(self, group: str, index: int) -> dict[int, int]:
        """Map every reachable reading to the originals that produce it.

        One pass over the original domain per (group, candidate) is built
        lazily and cached, so the per-reading kernels below are simple lookups.
        """

        key = (group, index)
        cached = self._kernel_cache.get(key)
        if cached is not None:
            return cached
        choice = self.puzzle.groups[group][index]
        black, white = self.puzzle.black, self.puzzle.white
        rule = self.puzzle.rounding
        images: dict[int, int] = {}
        for original in range(self.puzzle.domain_low, self.puzzle.domain_high + 1):
            produced = clamp(round_value(choice.apply(original), rule), black, white)
            images[produced] = images.get(produced, 0) | (1 << original)
        self._kernel_cache[key] = images
        return images

    def _kernel(self, group: str, index: int, value: int) -> int:
        """Originals that, under candidate ``index`` of ``group``, read ``value``."""

        return self._images(group, index).get(value, 0)

    # -- ordering -------------------------------------------------------
    def _order_groups(self) -> list[str]:
        """Order groups to fix overlap calibration cells as early as possible.

        Groups that share a cell are visited consecutively; within the
        connected components the one touching most readings goes first.  The
        order only affects speed, never the set of retained assignments.
        """

        adjacency: dict[str, set[str]] = {name: set() for name in self.group_names}
        for _cell, readings in self._cell_readings:
            if len(readings) > 1:
                for group, _value in readings:
                    for other, _other in readings:
                        if other != group:
                            adjacency[group].add(other)

        remaining = set(self.group_names)
        ordered: list[str] = []
        while remaining:
            seed = min(
                remaining,
                key=lambda name: (-len(adjacency[name]), self.group_names.index(name)),
            )
            stack = [seed]
            component: list[str] = []
            while stack:
                node = stack.pop()
                if node in component:
                    continue
                component.append(node)
                remaining.discard(node)
                stack.extend(sorted(adjacency[node]))
            component.sort(key=lambda name: (-len(adjacency[name]),
                                             self.group_names.index(name)))
            ordered.extend(component)
        return ordered

    # -- assignment enumeration ----------------------------------------
    def _enumerate_with_masks(
        self,
    ) -> Iterator[tuple[tuple[int, ...], list[int]]]:
        """Yield ``(indices, cell_masks)`` for every consistent assignment.

        ``indices`` holds one candidate index per group, aligned with
        ``self.group_names``; ``cell_masks`` holds, per cell in
        ``self.puzzle.cells()`` order, the set of originals able to explain all
        of that cell's readings under the assignment.

        The recursion is a complete depth-first search over the ordered group
        list.  Each decision only touches the cells the group actually read, so
        the per-node work is proportional to the group's own footprint.  A
        branch is cut as soon as some cell's set empties.
        """

        n_groups = len(self.group_names)
        cell_count = len(self._cell_readings)
        indices = [0] * n_groups
        domain_mask = self._domain_mask
        known = self.puzzle.known_originals
        kernel = self._kernel

        # For each group, the (cell_index, value) readings it must satisfy.
        footprint: dict[str, list[tuple[int, int]]] = {
            name: [] for name in self.group_names
        }
        for cell_index, (_cell, readings) in enumerate(self._cell_readings):
            for group, value in readings:
                footprint[group].append((cell_index, value))

        decisions = [
            (self.group_names.index(name), name) for name in self._search_order
        ]
        leaves = {"count": 0}
        nodes = {"count": 0}
        node_budget = max(20 * self.max_assignments, 500_000)

        def recurse(step: int, masks: list[int]):
            nodes["count"] += 1
            if nodes["count"] > node_budget:
                raise TooManyAssignments(
                    f"the parameter search exceeded its work budget of "
                    f"{node_budget} nodes; narrow the candidate lists or "
                    "raise max_assignments"
                )
            if step == len(decisions):
                leaves["count"] += 1
                if leaves["count"] > self.max_assignments:
                    raise TooManyAssignments(
                        f"more than max_assignments={self.max_assignments} "
                        "calibration-consistent parameter assignments; the "
                        "candidate lists are too permissive for exhaustive "
                        "retention.  Narrow the candidates or raise the "
                        "limit explicitly."
                    )
                yield list(indices), masks
                return
            group_index, name = decisions[step]
            touched = footprint[name]
            for candidate_index in range(len(self.puzzle.groups[name])):
                indices[group_index] = candidate_index
                updated = list(masks)
                ok = True
                for cell_index, value in touched:
                    mask = updated[cell_index] & kernel(
                        name, candidate_index, value
                    )
                    if mask == 0:
                        ok = False
                        break
                    known_value = known.get(self._cell_readings[cell_index][0])
                    if known_value is not None:
                        if not (mask >> known_value) & 1:
                            ok = False
                            break
                        mask = 1 << known_value
                    updated[cell_index] = mask
                if not ok:
                    continue
                yield from recurse(step + 1, updated)

        yield from recurse(0, [domain_mask] * cell_count)

    def consistent_assignments(self) -> list[tuple[tuple[int, ...], list[int]]]:
        """Every calibration-consistent parameter assignment, in search order.

        Each entry is ``(indices, masks)``: candidate index per group and the
        feasible original bit set per cell.
        """

        return list(self._enumerate_with_masks())

    # -- analysis -------------------------------------------------------
    def analyze(self) -> Report:
        consistent = self.consistent_assignments()
        if not consistent:
            return Report(
                satisfiable=False,
                pairs=(),
                assignments=(),
                conflict=self._minimal_conflict(),
            )

        assignments = tuple(
            {
                name: self.puzzle.groups[name][index]
                for name, index in zip(self.group_names, indices)
            }
            for indices, _masks in consistent
        )
        cell_index = {cell: i for i, (cell, _r) in enumerate(self._cell_readings)}

        pair_results = [
            self._judge_pair(cell_a, cell_b, cell_index, consistent)
            for cell_a, cell_b in self.puzzle.pairs
        ]
        return Report(
            satisfiable=True,
            pairs=tuple(pair_results),
            assignments=assignments,
            sample=self._solution(consistent[0]),
        )

    def _judge_pair(self, cell_a, cell_b, cell_index, consistent) -> PairResult:
        index_a = cell_index[cell_a]
        index_b = cell_index[cell_b]
        equal_witness = None
        differ_witness = None
        for indices, masks in consistent:
            mask_a = masks[index_a]
            mask_b = masks[index_b]
            if equal_witness is None:
                shared = mask_a & mask_b
                if shared:
                    value = _min_bit(shared)
                    equal_witness = self._solution(
                        (indices, masks),
                        overrides={cell_a: value, cell_b: value},
                    )
            if differ_witness is None:
                forced_equal = mask_a.bit_count() == 1 and mask_a == mask_b
                if not forced_equal:
                    value_a, value_b = _differing_values(mask_a, mask_b)
                    differ_witness = self._solution(
                        (indices, masks),
                        overrides={cell_a: value_a, cell_b: value_b},
                    )
            if equal_witness is not None and differ_witness is not None:
                break

        equal_possible = equal_witness is not None
        differ_possible = differ_witness is not None
        if equal_possible and differ_possible:
            verdict = BOTH_POSSIBLE
        elif equal_possible:
            verdict = MUST_SAME
        elif differ_possible:
            verdict = MUST_DIFFER
        else:  # pragma: no cover - unreachable while the base is consistent
            raise RuntimeError(
                f"pair {(cell_a, cell_b)!r} has neither an equal nor a "
                "differing explanation"
            )
        return PairResult(
            cell_a=cell_a,
            cell_b=cell_b,
            verdict=verdict,
            equal_possible=equal_possible,
            differ_possible=differ_possible,
            equal_witness=equal_witness,
            differ_witness=differ_witness,
        )

    def _solution(
        self,
        enumerated: tuple[Sequence[int], Sequence[int]],
        overrides: Mapping[str, int] | None = None,
    ) -> Solution:
        indices, masks = enumerated
        parameters = {
            name: self.puzzle.groups[name][index]
            for name, index in zip(self.group_names, indices)
        }
        originals = {
            cell: _min_bit(masks[i])
            for i, (cell, _readings) in enumerate(self._cell_readings)
        }
        if overrides:
            originals.update(overrides)
        return Solution(parameters=parameters, originals=originals)

    # -- unsat diagnostics ---------------------------------------------
    def _minimal_conflict(self) -> ConflictCore:
        """Shrink the request to a small irreducible unsatisfiable set.

        Deletion passes run to a fixed point over both axes: first drop every
        observation whose removal keeps the rest unsatisfiable, then every
        known original whose removal keeps the rest unsatisfiable.  Dropping a
        known original can make an observation newly deletable, so the two
        passes alternate until neither changes anything.  The result is a set
        where removing *any* single member restores satisfiability.
        """

        observations = list(self.puzzle.observations)
        known = dict(self.puzzle.known_originals)

        changed = True
        while changed:
            changed = False
            index = 0
            while index < len(observations):
                trial = observations[:index] + observations[index + 1 :]
                if not self._subset_satisfiable(trial, known):
                    observations = trial
                    changed = True
                else:
                    index += 1

            present = {obs.cell for obs in observations}
            known = {
                cell: value for cell, value in known.items() if cell in present
            }
            for cell in list(known):
                trial_known = {c: v for c, v in known.items() if c != cell}
                if not self._subset_satisfiable(observations, trial_known):
                    known = trial_known
                    changed = True

        groups = {
            name: tuple(choices)
            for name, choices in self.puzzle.groups.items()
            if any(obs.group == name for obs in observations)
        }
        return ConflictCore(
            observations=tuple(
                (obs.cell, obs.group, obs.value) for obs in observations
            ),
            known_originals=known,
            groups=groups,
            rounding=self.puzzle.rounding,
            black=self.puzzle.black,
            white=self.puzzle.white,
            domain_low=self.puzzle.domain_low,
            domain_high=self.puzzle.domain_high,
        )

    def _subset_satisfiable(
        self,
        observations: Sequence[Observation],
        known: Mapping[str, int] | None = None,
    ) -> bool:
        if not observations:
            # Nothing is recorded, so nothing can contradict.
            return True
        cells = {obs.cell for obs in observations}
        used_groups = {obs.group for obs in observations}
        if known is None:
            known = self.puzzle.known_originals
        selected_known = {
            cell: value for cell, value in known.items() if cell in cells
        }
        sub = Puzzle(
            groups={
                name: tuple(choices)
                for name, choices in self.puzzle.groups.items()
                if name in used_groups
            },
            observations=list(observations),
            pairs=[],
            rounding=self.puzzle.rounding,
            black=self.puzzle.black,
            white=self.puzzle.white,
            known_originals=selected_known,
            domain_low=self.puzzle.domain_low,
            domain_high=self.puzzle.domain_high,
        )
        return bool(
            Judge(sub, max_assignments=self.max_assignments)
            .consistent_assignments()
        )


def _differing_values(mask_a: int, mask_b: int) -> tuple[int, int]:
    """Pick ``value_a in mask_a`` and ``value_b in mask_b`` that differ.

    The caller guarantees the pair is not forced equal, i.e. the masks are not
    the same singleton.
    """

    value_a = _min_bit(mask_a)
    alternatives = mask_b & ~(1 << value_a)
    if alternatives:
        return value_a, _min_bit(alternatives)
    # mask_b is exactly {value_a}, so mask_a must hold another value for the
    # pair to differ.
    return _min_bit(mask_a & ~(1 << value_a)), value_a


# ---------------------------------------------------------------------------
# module-level convenience
# ---------------------------------------------------------------------------


def analyze(puzzle: Puzzle, max_assignments: int = MAX_ASSIGNMENTS) -> Report:
    """Convenience wrapper equivalent to ``Judge(puzzle).analyze()``."""

    return Judge(puzzle, max_assignments=max_assignments).analyze()


def replay_conflict(core: ConflictCore) -> Report:
    """Rebuild a conflict core from its request and re-analyze it.

    The returned report's ``satisfiable`` must be ``False``; that is the
    machine-checkable proof that the reported small set really has no
    explanation.
    """

    return analyze(core.to_puzzle())
