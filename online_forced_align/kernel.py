"""Online forced-alignment kernel.

Implements the streaming (online) forced alignment rule described in the task:

* The state lattice is ``[blank, t0, blank, t1, blank, ..., t_{n-1}, blank]``.
  Every position has its own state id, so two identical consecutive tokens get
  two distinct state numbers even though they share one label/score column.
* Between two consecutive frames a path may: stay on the same state, advance
  by one cell, or skip one blank cell (a +2 jump from token ``k-1`` to token
  ``k``).  The skip is legal only when the two adjacent tokens are different;
  two identical consecutive tokens must traverse the intervening blank.
* After each shard the kernel keeps every score-tied best path for every
  current state that can still reach one of the two legal terminals
  (last token, trailing blank) within the remaining frames.  It publishes the
  longest frame-attribution prefix on which *all* those candidate histories
  agree (the stable / locked prefix).
* At stream end only the last token and the trailing blank are legal terminals;
  the globally best terminal(s) are selected and equal-score divergences are
  reported separately.
* Feeding the same shard again (by explicit frame indices or ``shard_id``) and
  restoring a checkpoint never announces a frame twice: publication is a
  monotone prefix and publish events partition the locked prefix into disjoint
  frame ranges.

Only the Python standard library is used.
"""

from __future__ import annotations

import json
import operator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Hashable, Mapping, Optional, Sequence

__all__ = [
    "OnlineForcedAligner",
    "Publication",
    "PublishEvent",
    "FrameAssignment",
    "TokenLock",
    "FinalAlignment",
    "TiePoint",
    "StateAlternative",
    "TokenSpan",
    "EnumeratedPath",
    "StateRef",
    "OnlineAlignError",
    "IncompleteStreamError",
    "CheckpointError",
    "align_full",
    "build_states",
    "legal_successors",
    "legal_predecessors",
    "skip_legal",
    "terminal_state_ids",
    "shortest_distances",
    "normalize_frame",
    "enumerate_all_paths",
]

Label = Hashable
INF = 10**18
CHECKPOINT_FORMAT = "online-forced-aligner-checkpoint"
CHECKPOINT_VERSION = 1


class OnlineAlignError(ValueError):
    """Base class for kernel input/state errors."""


class IncompleteStreamError(OnlineAlignError):
    """``finish()`` was called before the contiguous frame prefix reached T."""


class CheckpointError(OnlineAlignError):
    """A checkpoint payload is missing or incompatible."""


# ---------------------------------------------------------------------------
# State lattice
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StateRef:
    """One cell of the expanded blank/token lattice.

    ``id`` is the cell index (and the per-frame DP column of the state, not
    the score-label column).  ``token_index`` is the transcription ordinal for
    token states (``-1`` for blanks); ``blank_index`` is the blank ordinal
    (``0`` for the leading blank, ``k+1`` for the blank after token ``k``).
    """

    id: int
    kind: str  # "blank" | "token"
    token_index: int
    blank_index: int
    label: Label


def build_states(tokens: Sequence[Label], blank: Label) -> tuple[StateRef, ...]:
    """Build ``[B0, t0, B1, t1, ..., t_{n-1}, Bn]`` (length ``2n+1``)."""
    states: list[StateRef] = [StateRef(0, "blank", -1, 0, blank)]
    for k, token in enumerate(tokens):
        states.append(StateRef(len(states), "token", k, -1, token))
        states.append(StateRef(len(states), "blank", -1, k + 1, blank))
    return tuple(states)


def skip_legal(states: Sequence[StateRef], src: int, dst: int) -> bool:
    """Whether the +2 ``src -> dst`` edge skips the blank between two tokens.

    The edge goes from token ``k-1`` (id ``2k-1``) to token ``k``
    (id ``2k+1``) and exists only when the two token labels differ.  Equal
    consecutive tokens must pass through the blank cell explicitly.
    """
    if dst != src + 2:
        return False
    if not (0 <= src < len(states) and 0 <= dst < len(states)):
        return False
    s = states[src]
    d = states[dst]
    if s.kind != "token" or d.kind != "token":
        return False
    if d.token_index != s.token_index + 1:
        return False
    return d.label != s.label


def legal_successors(states: Sequence[StateRef], p: int) -> tuple[int, ...]:
    """All states reachable from ``p`` in one frame (including staying)."""
    out = [p]  # stay
    if p + 1 < len(states):
        out.append(p + 1)  # advance one cell
    if p + 2 < len(states) and skip_legal(states, p, p + 2):
        out.append(p + 2)  # skip the intervening blank
    return tuple(out)


def legal_predecessors(states: Sequence[StateRef], p: int) -> tuple[int, ...]:
    """All states that can transition into ``p`` in one frame."""
    out = [p]  # stay
    if p - 1 >= 0:
        out.append(p - 1)  # advance one cell from p-1
    if p - 2 >= 0 and skip_legal(states, p - 2, p):
        out.append(p - 2)  # skip blank from p-2
    return tuple(out)


def terminal_state_ids(n_tokens: int) -> tuple[int, ...]:
    """The two legal terminal states: last token (``2n-1``) and final blank
    (``2n``).  An empty transcription has only the single blank state ``0``.
    """
    if n_tokens <= 0:
        return (0,)
    return (2 * n_tokens - 1, 2 * n_tokens)


def shortest_distances(
    states: Sequence[StateRef], terminals: Sequence[int]
) -> list[int]:
    """Minimum number of frame transitions needed to reach a terminal.

    The graph is monotone (edges only stay or move right), so this is a
    backward dynamic program over state ids.  Staying never helps reach the
    end sooner and is ignored in the distance recurrence.
    """
    p_count = len(states)
    term = set(terminals)
    dist = [INF] * p_count
    for p in terminals:
        if 0 <= p < p_count:
            dist[p] = 0
    for p in range(p_count - 1, -1, -1):
        if p in term:
            continue
        best = INF
        if p + 1 < p_count and dist[p + 1] < INF:
            best = min(best, 1 + dist[p + 1])
        if p + 2 < p_count and skip_legal(states, p, p + 2) and dist[p + 2] < INF:
            best = min(best, 1 + dist[p + 2])
        dist[p] = best
    return dist


# ---------------------------------------------------------------------------
# Score normalization
# ---------------------------------------------------------------------------


def _as_score(value: Any) -> int:
    # operator.index accepts ints (and integer-like objects) but rejects floats.
    return operator.index(value)


def normalize_frame(
    frame: Any, labels: Sequence[Label], label_index: Mapping[Label, int]
) -> tuple[int, ...]:
    """Normalize one frame to integer scores in ``labels`` column order.

    A frame may be a mapping ``label -> int`` or a sequence of ints aligned
    with ``labels``.
    """
    if isinstance(frame, Mapping):
        row: list[int] = []
        for label in labels:
            if label not in frame:
                raise KeyError(f"score frame is missing label {label!r}")
            row.append(_as_score(frame[label]))
        return tuple(row)
    seq = tuple(frame)
    if len(seq) != len(labels):
        raise ValueError(
            f"score frame has {len(seq)} columns but labels define "
            f"{len(labels)} columns"
        )
    return tuple(_as_score(v) for v in seq)


# ---------------------------------------------------------------------------
# DP with exact tie predecessor sets
# ---------------------------------------------------------------------------


def forward_dp(
    states: Sequence[StateRef],
    column_of_state: Sequence[int],
    rows: Sequence[tuple[int, ...]],
) -> tuple[list[list[Optional[int]]], list[list[list[int]]]]:
    """Run the frame-wise Viterbi DP.

    Returns ``best[t][p]`` (best integer score for frames ``0..t`` ending at
    state ``p`` at frame ``t``; ``None`` = unreachable) and
    ``preds[t][p]`` = all predecessor states ``q`` whose best score ties for
    the maximum into ``p`` at frame ``t``.  The tie predecessor DAG encodes
    every score-optimal path (ties are kept exactly, no float arithmetic).

    Before frame 0 the path sits at state 0 with score 0 (the leading blank
    cell); the first frame may stay there or advance to token 0.
    """
    p_count = len(states)
    t_count = len(rows)
    best: list[list[Optional[int]]] = [[None] * p_count for _ in range(t_count)]
    preds: list[list[list[int]]] = [
        [[] for _ in range(p_count)] for _ in range(t_count)
    ]
    prev: list[Optional[int]] = [None] * p_count
    prev[0] = 0
    for t, row in enumerate(rows):
        cur: list[Optional[int]] = [None] * p_count
        emission = [row[column_of_state[p]] for p in range(p_count)]
        for p in range(p_count):
            best_value: Optional[int] = None
            best_preds: list[int] = []
            for q in legal_predecessors(states, p):
                if prev[q] is None:
                    continue
                value = prev[q] + emission[p]
                if best_value is None or value > best_value:
                    best_value = value
                    best_preds = [q]
                elif value == best_value:
                    best_preds.append(q)
            cur[p] = best_value
            preds[t][p] = best_preds
        best[t] = cur
        prev = cur
    return best, preds


@dataclass(frozen=True)
class Consensus:
    length: int
    frame_state_sets: tuple[tuple[int, ...], ...]
    locked_states: tuple[int, ...]


def compute_consensus(
    states: Sequence[StateRef],
    best: Sequence[Sequence[Optional[int]]],
    preds: Sequence[Sequence[Sequence[int]]],
    candidates: Sequence[int],
) -> Consensus:
    """Longest frame prefix unanimous across all optimal paths to candidates.

    ``candidates`` are the current frame's states whose own tied-best histories
    must be retained (e.g. all viable states, or the winning terminals).
    The optimal-predecessor DAG is traversed backwards from the candidates;
    ``frame_state_sets[t]`` is exactly the set of state ids assigned at frame
    ``t`` by at least one of the retained optimal histories.  The published
    prefix ends at the first frame whose set has more than one state.
    """
    t_count = len(best)
    p_count = len(states)
    if t_count == 0:
        return Consensus(0, (), ())
    live = [[False] * p_count for _ in range(t_count)]
    last = t_count - 1
    for p in candidates:
        if 0 <= p < p_count and best[last][p] is not None:
            live[last][p] = True
    for t in range(last, 0, -1):
        for p in range(p_count):
            if live[t][p]:
                for q in preds[t][p]:
                    live[t - 1][q] = True
    frame_sets = tuple(
        tuple(p for p in range(p_count) if live[t][p]) for t in range(t_count)
    )
    length = t_count
    for t, states_at_t in enumerate(frame_sets):
        if len(states_at_t) != 1:
            length = t
            break
    locked = tuple(frame_sets[t][0] for t in range(length))
    return Consensus(length, frame_sets, locked)


def count_optimal_paths(
    states: Sequence[StateRef],
    best: Sequence[Sequence[Optional[int]]],
    preds: Sequence[Sequence[Sequence[int]]],
) -> list[list[int]]:
    """Count optimal paths represented by the tie DAG (arbitrary precision)."""
    p_count = len(states)
    t_count = len(best)
    counts = [[0] * p_count for _ in range(t_count)]
    if t_count == 0:
        return counts
    for p in range(p_count):
        if best[0][p] is not None:
            counts[0][p] = 1
    for t in range(1, t_count):
        for p in range(p_count):
            counts[t][p] = sum(counts[t - 1][q] for q in preds[t][p])
    return counts


def reconstruct_best_path(
    preds: Sequence[Sequence[Sequence[int]]], end_state: int
) -> tuple[int, ...]:
    """Reconstruct one canonical optimal state sequence ending at ``end_state``."""
    t_count = len(preds)
    path = [0] * t_count
    p = end_state
    for t in range(t_count - 1, -1, -1):
        path[t] = p
        if t > 0:
            p = preds[t][p][0]
    return tuple(path)


# ---------------------------------------------------------------------------
# Public result / event objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FrameAssignment:
    """The definitive state/label attribution of one locked frame."""

    frame: int
    state_id: int
    token_index: Optional[int]  # None when the frame is assigned to a blank
    label: Label


@dataclass(frozen=True)
class TokenLock:
    """Locked frame attribution for one transcription token position.

    The token ordinal is always the transcription index (two identical words
    are different ordinals/state ids).  ``frames`` are the global frame indices
    already unanimously attributed to this token inside the locked prefix.
    ``run_open`` is true when the locked prefix ends on this token's state, so
    the run's end may still move forward as more frames arrive (the published
    frame indices themselves never change).
    """

    token_index: int
    label: Label
    state_id: int
    frames: tuple[int, ...]
    start_frame: Optional[int]
    end_frame: Optional[int]
    run_open: bool


@dataclass(frozen=True)
class PublishEvent:
    """One publication increment: frames ``[from_frame, to_frame)`` became
    locked together and are announced exactly once."""

    seq: int
    from_frame: int
    to_frame: int
    assignments: tuple[FrameAssignment, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "from_frame": self.from_frame,
            "to_frame": self.to_frame,
            "assignments": [
                {
                    "frame": a.frame,
                    "state_id": a.state_id,
                    "token_index": a.token_index,
                    "label": a.label,
                }
                for a in self.assignments
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PublishEvent":
        return cls(
            seq=int(data["seq"]),
            from_frame=int(data["from_frame"]),
            to_frame=int(data["to_frame"]),
            assignments=tuple(
                FrameAssignment(
                    frame=int(a["frame"]),
                    state_id=int(a["state_id"]),
                    token_index=None
                    if a.get("token_index") is None
                    else int(a["token_index"]),
                    label=a["label"],
                )
                for a in data.get("assignments", ())
            ),
        )


@dataclass(frozen=True)
class Publication:
    """Current stable-prefix publication after a feed/read."""

    revision: int
    total_frames: int
    received_prefix: int
    committed_frames: int
    newly_locked_frames: tuple[int, ...]
    locked_states: tuple[int, ...]
    locked_assignments: tuple[FrameAssignment, ...]
    token_locks: tuple[TokenLock, ...]
    first_divergent_frame: Optional[int]
    candidate_states: tuple[int, ...]
    frame_state_sets: tuple[tuple[int, ...], ...]
    duplicate: bool
    event_seq: Optional[int]


@dataclass(frozen=True)
class StateAlternative:
    state_id: int
    token_index: Optional[int]
    label: Label


@dataclass(frozen=True)
class TiePoint:
    """A frame at which globally optimal full paths disagree on the state."""

    frame: int
    alternatives: tuple[StateAlternative, ...]


@dataclass(frozen=True)
class TokenSpan:
    token_index: int
    label: Label
    state_id: int
    first_frame: int
    frames: tuple[int, ...]


@dataclass(frozen=True)
class FinalAlignment:
    """Definitive whole-request alignment plus exact tie reporting."""

    total_frames: int
    best_score: int
    terminal_scores: Mapping[int, int]
    terminals: tuple[int, ...]
    winning_terminals: tuple[int, ...]
    terminal_tie: bool
    committed_frames: int
    locked_states: tuple[int, ...]
    tie_points: tuple[TiePoint, ...]
    optimal_path_count: int
    best_path: tuple[int, ...]
    token_spans: tuple[TokenSpan, ...]


@dataclass(frozen=True)
class EnumeratedPath:
    score: int
    states: tuple[int, ...]


# ---------------------------------------------------------------------------
# Online aligner
# ---------------------------------------------------------------------------


class OnlineForcedAligner:
    """Incremental online forced-alignment kernel.

    Typical usage::

        aligner = OnlineForcedAligner(tokens=["你", "好"], blank="<blank>",
                                      total_frames=T, labels=["<blank>", "你", "好"])
        pub = aligner.feed_frames(shard_frames, start=0, shard_id="s0")
        ...
        final = aligner.finish()

    The object is not thread-safe; one instance per request.  Checkpoints are
    plain JSON-safe dictionaries via :meth:`checkpoint` / :meth:`restore`.
    """

    def __init__(
        self,
        tokens: Sequence[Label],
        blank: Label,
        total_frames: int,
        labels: Optional[Sequence[Label]] = None,
    ) -> None:
        tokens_tuple = tuple(tokens)
        total = operator.index(total_frames)
        if total < 0:
            raise OnlineAlignError("total_frames must be non-negative")
        self._tokens = tokens_tuple
        self._blank = blank
        self._total = total
        self.states: tuple[StateRef, ...] = build_states(tokens_tuple, blank)
        self.n_tokens = len(tokens_tuple)
        self.terminals: tuple[int, ...] = terminal_state_ids(self.n_tokens)

        if labels is None:
            labels_tuple = tuple(dict.fromkeys([blank, *tokens_tuple]))
        else:
            labels_tuple = tuple(labels)
        if len(set(labels_tuple)) != len(labels_tuple):
            raise OnlineAlignError("labels must be unique")
        self.labels: tuple[Label, ...] = labels_tuple
        self._label_index: dict[Label, int] = {
            label: i for i, label in enumerate(labels_tuple)
        }
        for state in self.states:
            if state.label not in self._label_index:
                raise OnlineAlignError(
                    f"state label {state.label!r} is not present in labels "
                    f"{labels_tuple!r}"
                )
        self._column_of_state: list[int] = [
            self._label_index[state.label] for state in self.states
        ]
        self.distances: list[int] = shortest_distances(self.states, self.terminals)
        if self.distances[0] > total:
            raise OnlineAlignError(
                f"total_frames={total} is fewer than the minimum feasible "
                f"{self.distances[0]} frames needed to reach a legal terminal "
                "for this transcription (equal adjacent tokens require the "
                "intervening blank frames)"
            )

        self._rows: dict[int, tuple[int, ...]] = {}
        # Insertion-ordered set-like table of seen shard ids (keeps checkpoint
        # serialization deterministic while supporting O(1) redelivery checks).
        self._seen_shards: dict[Hashable, None] = {}
        self._announced_frames = 0
        self.events: list[PublishEvent] = []
        self.revision = 0
        self.last_publication: Optional[Publication] = None

    # -- basic properties ---------------------------------------------------

    @property
    def tokens(self) -> tuple[Label, ...]:
        return self._tokens

    @property
    def blank(self) -> Label:
        return self._blank

    @property
    def total_frames(self) -> int:
        return self._total

    def contiguous_prefix(self) -> int:
        """Length ``f`` of the received contiguous prefix ``[0, f)``."""
        f = 0
        while f in self._rows:
            f += 1
        return f

    @property
    def frames_received(self) -> int:
        return self.contiguous_prefix()

    @property
    def is_complete(self) -> bool:
        return self.contiguous_prefix() == self._total

    def announced_frames(self) -> int:
        """Number of frames covered by publish events so far."""
        return self._announced_frames

    def published_assignments(self) -> dict[int, FrameAssignment]:
        """Every announced frame -> its locked attribution (no frame twice)."""
        result: dict[int, FrameAssignment] = {}
        for event in self.events:
            for assignment in event.assignments:
                if assignment.frame in result:
                    raise RuntimeError(
                        f"frame {assignment.frame} published twice in events"
                    )
                result[assignment.frame] = assignment
        return result

    # -- feeding ------------------------------------------------------------

    def push(
        self,
        frame: Any,
        frame_index: Optional[int] = None,
        shard_id: Optional[Hashable] = None,
    ) -> Publication:
        """Feed a single frame.  Without ``frame_index`` it appends at the
        current contiguous prefix end."""
        start = self.contiguous_prefix() if frame_index is None else frame_index
        return self.feed_frames([frame], start=start, shard_id=shard_id)

    def feed_frames(
        self,
        frames: Sequence[Any],
        *,
        start: Optional[int] = None,
        shard_id: Optional[Hashable] = None,
    ) -> Publication:
        """Feed one shard of frames.

        ``start`` is the global frame index of the shard's first frame; when
        omitted the shard is appended at the end of the contiguous prefix.
        Re-delivery of a known ``shard_id`` is a no-op returning the current
        publication with ``duplicate=True``.  Frames whose global index was
        already processed are skipped individually (index-level idempotency).
        """
        frames = list(frames)
        if shard_id is not None and shard_id in self._seen_shards:
            publication, _ = self._evaluate(duplicate=True)
            self.last_publication = publication
            return publication

        duplicate = False
        if start is None:
            start = self.contiguous_prefix()
        start = operator.index(start)
        if start < 0:
            raise OnlineAlignError("start frame index must be non-negative")

        # Validate and normalize the whole shard before mutating kernel state,
        # so a malformed/out-of-range shard never leaves a half-fed aligner.
        pending: list[tuple[int, tuple[int, ...]]] = []
        for offset, frame in enumerate(frames):
            index = start + offset
            if index in self._rows:
                duplicate = True
                continue
            if index >= self._total:
                raise OnlineAlignError(
                    f"frame index {index} is outside the request's total "
                    f"frame count {self._total}"
                )
            row = normalize_frame(frame, self.labels, self._label_index)
            pending.append((index, row))
        for index, row in pending:
            self._rows[index] = row

        if shard_id is not None:
            self._seen_shards[shard_id] = None
        self.revision += 1

        publication, _consensus = self._evaluate(duplicate=duplicate)
        old_announced = self._announced_frames
        if publication.committed_frames > old_announced:
            new_length = publication.committed_frames
            new_assignments = tuple(
                a
                for a in publication.locked_assignments
                if old_announced <= a.frame < new_length
            )
            event = PublishEvent(
                seq=len(self.events) + 1,
                from_frame=old_announced,
                to_frame=new_length,
                assignments=new_assignments,
            )
            self.events.append(event)
            self._announced_frames = new_length
            publication = replace(
                publication,
                newly_locked_frames=tuple(range(old_announced, new_length)),
                event_seq=event.seq,
            )
        elif publication.committed_frames < old_announced:
            # The stable prefix is a monotone commitment; a shrink means a
            # restored/inconsistent state rather than a valid stream.
            raise RuntimeError(
                "internal error: stable publication prefix shrank from "
                f"{old_announced} to {publication.committed_frames}"
            )
        else:
            publication = replace(
                publication, newly_locked_frames=(), event_seq=None
            )

        self.last_publication = publication
        return publication

    def current_publication(self) -> Publication:
        """Recompute the publication from all retained frames without adding an
        event (used after checkpoint restore or for polling)."""
        publication, _ = self._evaluate(duplicate=False)
        self.last_publication = publication
        return publication

    # -- evaluation ---------------------------------------------------------

    def _empty_token_locks(self) -> tuple[TokenLock, ...]:
        return tuple(
            TokenLock(k, token, 2 * k + 1, (), None, None, False)
            for k, token in enumerate(self._tokens)
        )

    def _build_token_locks(
        self, locked_states: Sequence[int], received_prefix: int
    ) -> tuple[TokenLock, ...]:
        locks: list[TokenLock] = []
        prefix_ends_on = locked_states[-1] if locked_states else -1
        # While frames remain, a token run ending at the locked prefix edge may
        # still be extended; once the whole request has arrived the final
        # alignment (FinalAlignment) carries the authoritative spans.
        run_may_open = received_prefix < self._total
        for k, token in enumerate(self._tokens):
            state_id = 2 * k + 1
            frames = tuple(
                t for t, state_id_at_t in enumerate(locked_states)
                if state_id_at_t == state_id
            )
            if frames:
                locks.append(
                    TokenLock(
                        token_index=k,
                        label=token,
                        state_id=state_id,
                        frames=frames,
                        start_frame=frames[0],
                        end_frame=frames[-1],
                        run_open=run_may_open and prefix_ends_on == state_id,
                    )
                )
            else:
                locks.append(
                    TokenLock(k, token, state_id, (), None, None, False)
                )
        return tuple(locks)

    def _evaluate(
        self, duplicate: bool
    ) -> tuple[Publication, Consensus]:
        f = self.contiguous_prefix()
        if f == 0:
            publication = Publication(
                revision=self.revision,
                total_frames=self._total,
                received_prefix=0,
                committed_frames=0,
                newly_locked_frames=(),
                locked_states=(),
                locked_assignments=(),
                token_locks=self._empty_token_locks(),
                first_divergent_frame=None,
                candidate_states=(),
                frame_state_sets=(),
                duplicate=duplicate,
                event_seq=None,
            )
            return publication, Consensus(0, (), ())

        rows = [self._rows[t] for t in range(f)]
        best, preds = forward_dp(self.states, self._column_of_state, rows)
        remaining = self._total - f
        candidates = tuple(
            p
            for p in range(len(self.states))
            if best[f - 1][p] is not None and self.distances[p] <= remaining
        )
        consensus = compute_consensus(self.states, best, preds, candidates)
        length = consensus.length

        assignments = tuple(
            FrameAssignment(
                frame=t,
                state_id=sid,
                token_index=self.states[sid].token_index
                if self.states[sid].kind == "token"
                else None,
                label=self.states[sid].label,
            )
            for t, sid in enumerate(consensus.locked_states)
        )
        token_locks = self._build_token_locks(consensus.locked_states, f)
        publication = Publication(
            revision=self.revision,
            total_frames=self._total,
            received_prefix=f,
            committed_frames=length,
            newly_locked_frames=(),
            locked_states=consensus.locked_states,
            locked_assignments=assignments,
            token_locks=token_locks,
            first_divergent_frame=length if length < f else None,
            candidate_states=candidates,
            frame_state_sets=consensus.frame_state_sets,
            duplicate=duplicate,
            event_seq=None,
        )
        return publication, consensus

    # -- finalization -------------------------------------------------------

    def finish(self) -> FinalAlignment:
        """Compute the definitive whole-request alignment.

        Requires all ``total_frames`` contiguous frames to have been fed.
        Only the last-token and trailing-blank states are legal terminals;
        the globally best terminal score is selected and all equal-score
        divergences are reported.
        """
        f = self.contiguous_prefix()
        if f != self._total:
            raise IncompleteStreamError(
                f"finish() requires all {self._total} frames but the contiguous "
                f"prefix is only {f}"
            )
        rows = [self._rows[t] for t in range(self._total)]
        best, preds = forward_dp(self.states, self._column_of_state, rows)
        t_last = self._total - 1
        terminal_scores: dict[int, int] = {}
        for terminal in self.terminals:
            score = best[t_last][terminal]
            if score is not None:
                terminal_scores[terminal] = score
        if not terminal_scores:
            raise OnlineAlignError("no legal terminal state is reachable")
        best_score = max(terminal_scores.values())
        winners = tuple(
            terminal for terminal in self.terminals
            if terminal_scores.get(terminal) == best_score
        )
        terminal_tie = len(winners) > 1

        consensus = compute_consensus(self.states, best, preds, winners)
        tie_points: list[TiePoint] = []
        for t, states_at_t in enumerate(consensus.frame_state_sets):
            if len(states_at_t) > 1:
                alternatives = tuple(
                    StateAlternative(
                        state_id=p,
                        token_index=self.states[p].token_index
                        if self.states[p].kind == "token"
                        else None,
                        label=self.states[p].label,
                    )
                    for p in states_at_t
                )
                tie_points.append(TiePoint(frame=t, alternatives=alternatives))

        counts = count_optimal_paths(self.states, best, preds)
        optimal_count = sum(counts[t_last][p] for p in winners)
        best_path = reconstruct_best_path(preds, winners[0])

        token_spans: list[TokenSpan] = []
        for k, token in enumerate(self._tokens):
            state_id = 2 * k + 1
            frames = tuple(
                t for t, state_at_t in enumerate(best_path)
                if state_at_t == state_id
            )
            token_spans.append(
                TokenSpan(
                    token_index=k,
                    label=token,
                    state_id=state_id,
                    first_frame=frames[0] if frames else -1,
                    frames=frames,
                )
            )

        return FinalAlignment(
            total_frames=self._total,
            best_score=best_score,
            terminal_scores=dict(terminal_scores),
            terminals=self.terminals,
            winning_terminals=winners,
            terminal_tie=terminal_tie,
            committed_frames=consensus.length,
            locked_states=consensus.locked_states,
            tie_points=tuple(tie_points),
            optimal_path_count=optimal_count,
            best_path=best_path,
            token_spans=tuple(token_spans),
        )

    # -- checkpoint / recovery ---------------------------------------------

    def checkpoint(self) -> dict[str, Any]:
        """Return a JSON-safe, deep-copyable checkpoint dictionary."""
        return {
            "format": CHECKPOINT_FORMAT,
            "version": CHECKPOINT_VERSION,
            "tokens": list(self._tokens),
            "blank": self._blank,
            "labels": list(self.labels),
            "total_frames": self._total,
            "frames": [
                {"index": index, "scores": list(row)}
                for index, row in sorted(self._rows.items())
            ],
            "seen_shards": list(self._seen_shards),
            "announced_frames": self._announced_frames,
            "revision": self.revision,
            "events": [event.to_dict() for event in self.events],
        }

    @classmethod
    def restore(cls, checkpoint: Mapping[str, Any]) -> "OnlineForcedAligner":
        """Rebuild an aligner from a :meth:`checkpoint` dictionary."""
        if not isinstance(checkpoint, Mapping):
            raise CheckpointError("checkpoint must be a mapping")
        if checkpoint.get("format") != CHECKPOINT_FORMAT:
            raise CheckpointError(
                f"unsupported checkpoint format: {checkpoint.get('format')!r}"
            )
        try:
            aligner = cls(
                tokens=checkpoint["tokens"],
                blank=checkpoint["blank"],
                total_frames=int(checkpoint["total_frames"]),
                labels=checkpoint.get("labels"),
            )
            for item in checkpoint.get("frames", ()):
                index = int(item["index"])
                aligner._rows[index] = tuple(
                    _as_score(score) for score in item["scores"]
                )
            aligner._seen_shards = {
                shard_id: None
                for shard_id in checkpoint.get("seen_shards", ())
            }
            aligner._announced_frames = int(
                checkpoint.get("announced_frames", 0)
            )
            aligner.revision = int(checkpoint.get("revision", 0))
            aligner.events = [
                PublishEvent.from_dict(data)
                for data in checkpoint.get("events", ())
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise CheckpointError(f"malformed checkpoint: {exc}") from exc
        aligner.last_publication = aligner.current_publication()
        return aligner

    def checkpoint_json(self) -> str:
        return json.dumps(self.checkpoint(), ensure_ascii=False)

    @classmethod
    def restore_json(cls, text: str) -> "OnlineForcedAligner":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CheckpointError(f"invalid checkpoint JSON: {exc}") from exc
        return cls.restore(payload)

    def write_checkpoint(self, path: str | Path) -> None:
        Path(path).write_text(self.checkpoint_json(), encoding="utf-8")

    @classmethod
    def read_checkpoint(cls, path: str | Path) -> "OnlineForcedAligner":
        return cls.restore_json(Path(path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Convenience whole-segment entry point and reference enumeration utility
# ---------------------------------------------------------------------------


def align_full(
    tokens: Sequence[Label],
    frames: Sequence[Any],
    blank: Label,
    labels: Optional[Sequence[Label]] = None,
) -> FinalAlignment:
    """Feed all frames of one request at once and return the final alignment."""
    aligner = OnlineForcedAligner(
        tokens=tokens, blank=blank, total_frames=len(frames), labels=labels
    )
    aligner.feed_frames(frames, start=0)
    return aligner.finish()


def enumerate_all_paths(
    tokens: Sequence[Label],
    frames: Sequence[Any],
    blank: Label,
    labels: Optional[Sequence[Label]] = None,
    *,
    terminals_only: bool = True,
) -> tuple[EnumeratedPath, ...]:
    """Exhaustively enumerate every legal frame/state path (reference utility).

    This is a simple independent-of-DP brute force used by tests and for
    small-sample cross-checks; do not use it on long streams (exponential).
    """
    states = build_states(tokens, blank)
    if labels is None:
        labels = tuple(dict.fromkeys([blank, *tuple(tokens)]))
    label_index = {label: i for i, label in enumerate(labels)}
    rows = [normalize_frame(frame, labels, label_index) for frame in frames]
    column_of_state = [label_index[state.label] for state in states]
    terminals = set(terminal_state_ids(len(tokens)))
    results: list[EnumeratedPath] = []

    def dfs(t: int, previous: int, seq: list[int], score: int) -> None:
        if t == len(rows):
            if not terminals_only or seq[-1] in terminals:
                results.append(EnumeratedPath(score, tuple(seq)))
            return
        for state in legal_successors(states, previous):
            dfs(
                t + 1,
                state,
                [*seq, state],
                score + rows[t][column_of_state[state]],
            )

    dfs(0, 0, [], 0)
    return tuple(results)
