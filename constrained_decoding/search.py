"""Bounded enumeration of complete token sequences and a tiny beam search.

These routines build directly on the cached :class:`DecodeState` tree, so
forking / revisiting prefixes reuses states and masks.  The library itself is
score-agnostic: ``beam_search`` accepts an optional per-step score hook (for
example the gateway's model log-probabilities) while the *set* of expanded
tokens always comes from the constraint mask.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Sequence

from .decoder import DecodeState, Decoder


@dataclass(frozen=True)
class Completion:
    """One complete vocabulary-token sequence spelling a grammar sentence."""

    token_ids: tuple[int, ...]
    data: bytes
    text: str
    bytes_used: int

    def __len__(self) -> int:
        return len(self.token_ids)


def enumerate_completions(
    state: DecodeState | None = None,
    *,
    decoder: Decoder | None = None,
    limit: int | None = None,
) -> list[Completion]:
    """Depth-first enumeration of all complete token sequences from ``state``.

    At every reached prefix the walk follows exactly the mask's byte tokens
    (each guaranteed completable) and records a :class:`Completion` whenever
    the prefix is grammar-complete -- i.e. wherever EOS could be emitted.
    Walk continues through complete prefixes because a grammar may accept both
    a short sentence and a longer one sharing the same prefix.

    Args:
        state: starting state (default: ``decoder.root``).
        decoder: required if ``state`` is not given.
        limit: optional maximum number of completions to return.
    """
    if state is None:
        if decoder is None:
            raise ValueError("either state or decoder must be provided")
        state = decoder.root

    results: list[Completion] = []
    # Stack entries: (state, token path from the starting state).  The state
    # itself already carries the canonical path; we keep an explicit path so
    # resumed (external) states report only the suffix chosen after resume.
    stack: list[tuple[DecodeState, tuple[int, ...]]] = [(state, ())]

    while stack:
        current, path = stack.pop()
        allowed = current.allowed()
        if current.is_complete:
            try:
                text = current.data.decode("utf-8")
            except UnicodeDecodeError:
                # A complete grammar sentence is always a concatenation of
                # UTF-8 terminals, so this only happens for unusual setups;
                # fall back to the streaming visible text.
                from .grammar import visible_prefix_text

                text = visible_prefix_text(current.data)
            results.append(
                Completion(
                    token_ids=path,
                    data=current.data,
                    text=text,
                    bytes_used=len(current.data),
                )
            )
            if limit is not None and len(results) >= limit:
                return results

        # Push in reverse so vocabulary order is visited first by the LIFO.
        for token_id in reversed(allowed.token_ids):
            child = current.fork(token_id)
            stack.append((child, path + (token_id,)))

    return results


@dataclass
class Beam:
    """One beam hypothesis: a state plus accumulated score and path."""

    state: DecodeState
    score: float = 0.0
    path: tuple[int, ...] = field(default=())

    @property
    def visible_text(self) -> str:
        return self.state.visible_text

    @property
    def remaining_bytes(self) -> int:
        return self.state.remaining_bytes

    @property
    def is_complete(self) -> bool:
        return self.state.is_complete


ScoreFn = Callable[[DecodeState, int], float]


@dataclass
class BeamResult:
    """Output of :func:`beam_search`."""

    completed: list[Beam]
    active: list[Beam]

    def completed_texts(self) -> list[str]:
        return [beam.visible_text for beam in self.completed]


def beam_search(
    decoder: Decoder,
    *,
    beam_width: int = 4,
    score_fn: ScoreFn | None = None,
    max_steps: int | None = None,
    start: DecodeState | None = None,
    eos_score: float = 0.0,
) -> BeamResult:
    """Run a deterministic bounded beam search over allowed token forks.

    Each iteration expands every active beam with its constraint mask.  The
    independent EOS closes a beam when the current prefix is complete; byte
    tokens create cached child states.  Candidates are ranked by accumulated
    score (descending) with token path as a deterministic tie-breaker and
    truncated to ``beam_width``.

    ``score_fn(state, token_id)`` supplies the model's score for the chosen
    token (e.g. log-probability); when omitted every edge scores zero and the
    search is a deterministic breadth-ish enumeration truncated by path order.
    """
    if beam_width < 1:
        raise ValueError("beam_width must be >= 1")
    root_state = start if start is not None else decoder.root
    active: list[Beam] = [Beam(state=root_state, score=0.0, path=root_state.path)]
    completed: list[Beam] = []
    steps = 0

    while active and (max_steps is None or steps < max_steps):
        steps += 1
        candidates: list[Beam] = []
        for beam in active:
            allowed = beam.state.allowed()
            if allowed.eos_allowed:
                completed.append(
                    Beam(
                        state=beam.state,
                        score=beam.score + eos_score,
                        path=beam.path,
                    )
                )
            for token_id in allowed.token_ids:
                child = beam.state.fork(token_id)
                edge_score = 0.0 if score_fn is None else float(score_fn(beam.state, token_id))
                candidates.append(
                    Beam(
                        state=child,
                        score=beam.score + edge_score,
                        path=child.path,
                    )
                )

        if not candidates:
            break
        # Higher score first; on ties prefer lexicographically smaller path
        # for fully deterministic behavior.
        candidates.sort(key=lambda b: (-b.score, b.path))
        active = candidates[:beam_width]

    return BeamResult(completed=completed, active=active)
