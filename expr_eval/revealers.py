"""Branch reveal strategies for offline synthetic validation.

The real platform reveals the actual refinement branch when a read happens;
this library never fabricates that outcome itself.  Tests and local validation
inject a :class:`Revealer`.  All implementations here are deterministic or
seeded and operate only on synthetic specifications.
"""

from __future__ import annotations

import random
from collections import deque
from typing import Callable, Mapping, Protocol, Sequence

from .refinement import LayerBranch


class Revealer(Protocol):
    """Given the readable branches of one input, return the chosen index."""

    def reveal(self, input_id: str, branches: Sequence[LayerBranch]) -> int:
        ...


class ScriptedRevealer:
    """Deterministic per-input script of branch indices.

    ``script`` maps an input id to a sequence of indices consumed on successive
    reads of that input.  Indices are interpreted at the current tree level
    (after a branch is revealed, the next index addresses its children).
    """

    def __init__(self, script: Mapping[str, Sequence[int]]) -> None:
        self._queues: dict[str, deque[int]] = {
            str(input_id): deque(indices) for input_id, indices in script.items()
        }
        self.calls: list[tuple[str, int]] = []

    def reveal(self, input_id: str, branches: Sequence[LayerBranch]) -> int:
        queue = self._queues.get(input_id)
        if queue is None or not queue:
            raise RuntimeError(
                f"ScriptedRevealer has no scripted branch left for input {input_id!r}"
            )
        index = queue.popleft()
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError(f"scripted branch index must be an int, got {index!r}")
        if index < 0 or index >= len(branches):
            raise IndexError(
                f"scripted branch index {index} out of range for input {input_id!r} "
                f"with {len(branches)} available branch(es)"
            )
        self.calls.append((input_id, index))
        return index

    @property
    def call_count(self) -> int:
        return len(self.calls)


class RandomRevealer:
    """Seeded pseudo-random branch choice for reproducible property checks."""

    def __init__(self, seed: int | None = None) -> None:
        self.rng = random.Random(seed)
        self.calls: list[tuple[str, int]] = []

    def reveal(self, input_id: str, branches: Sequence[LayerBranch]) -> int:
        index = self.rng.randrange(len(branches))
        self.calls.append((input_id, index))
        return index


class AdversarialRevealer:
    """Reveal the branch that realizes the planner's minimax worst case.

    It tracks the per-input paths selected so far and asks the planner which
    branch maximizes ``cost + optimal continuation``.  Running the evaluator
    with this revealer must attain the planner's ``worst_case_cost`` exactly.
    """

    def __init__(
        self,
        planner: object,
        expr: object,
        threshold: object,
        paths_provider: Callable[[], Mapping[str, tuple[int, ...]]],
    ) -> None:
        self._planner = planner
        self._expr = expr
        self._threshold = threshold
        self._paths_provider = paths_provider
        self.calls: list[tuple[str, int]] = []

    def reveal(self, input_id: str, branches: Sequence[LayerBranch]) -> int:
        paths = dict(self._paths_provider())
        index = self._planner.best_branch_index(  # type: ignore[attr-defined]
            self._expr, self._threshold, paths, input_id
        )
        if index < 0 or index >= len(branches):
            raise AssertionError("planner returned an invalid adversarial branch index")
        self.calls.append((input_id, index))
        return index


RevealCallable = Callable[[str, Sequence[LayerBranch]], int]


def select_branch(revealer: object, input_id: str, branches: Sequence[LayerBranch]) -> int:
    """Adapt a :class:`Revealer` object or a plain ``(id, branches) -> int`` callable."""
    reveal = getattr(revealer, "reveal", None)
    if callable(reveal):
        index = reveal(input_id, branches)
    elif callable(revealer):
        index = revealer(input_id, branches)
    else:
        raise TypeError(
            "revealer must be a Revealer with reveal(input_id, branches) or a callable"
        )
    if not isinstance(index, int) or isinstance(index, bool):
        raise TypeError(f"revealer must return an int branch index, got {index!r}")
    if index < 0 or index >= len(branches):
        raise IndexError(
            f"revealer returned branch index {index} out of range "
            f"for input {input_id!r} with {len(branches)} branches"
        )
    return index
