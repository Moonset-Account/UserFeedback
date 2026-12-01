"""Core serial-link receiver model.

Frame format (one frame, one shared (width, drift) parameter set):

    start bit (LOW) | 7 data bits, LSB first | even parity | stop bit (HIGH)

Each of the 10 bits is sampled three times: at the bit centre and at the
two given left/right offsets.  A sample time is located by taking its
integer floor to index an observation cell.  The three sampled levels
undergo majority decision.

Missing cells ("missing samples" in the debugger export) are variables
with a single level each: if the same missing cell index is reached from
several samples -- including samples belonging to adjacent bits -- every
use refers to the *same* value.  Filling the cell independently per use
would fabricate evidence and is deliberately rejected (see
:func:`naive_independent_fill_decode` for the contrasting behaviour).

A continuous LOW run strictly longer than the configured reset bound is a
line reset.  After such a reset, a full bit width of continuous idle HIGH
must be seen before the receiver may lock onto another start edge.

All timing arithmetic is exact rational arithmetic (:mod:`fractions`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Iterable, Optional, Sequence

# ---------------------------------------------------------------------------
# Observation cell states
# ---------------------------------------------------------------------------

LOW = 0
HIGH = 1
MISSING = -1

_VALID_STATES = (LOW, HIGH, MISSING)

# Frame layout
_START = 0          # bit index of the start bit
_DATA = range(1, 8)  # bit indices of the seven LSB-first data bits
_PARITY = 8         # bit index of the even-parity bit
_STOP = 9           # bit index of the stop bit
_BITS_PER_FRAME = 10

# Safety limit on distinct missing-cell variables inside one frame.
_MAX_VARIABLES = 20


def _rational(value) -> Fraction:
    """Coerce *value* to :class:`Fraction` (ints, floats, strings, Fractions)."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(value)
    if isinstance(value, str):
        return Fraction(value)
    raise TypeError(f"cannot interpret {value!r} as a rational number")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Candidate:
    """One candidate parameter set shared by a whole frame.

    ``width`` is the nominal bit width in cell time units.  ``drift`` is the
    cumulative drift *per bit*: bit ``k`` centre time is

        edge + (k + 1/2) * width + k * drift
    """

    width: Fraction
    drift: Fraction = Fraction(0)

    def __post_init__(self) -> None:
        object.__setattr__(self, "width", _rational(self.width))
        object.__setattr__(self, "drift", _rational(self.drift))
        if self.width <= 0:
            raise ValueError("bit width must be positive")
        if self.width + self.drift <= 0:
            raise ValueError("effective bit step (width + drift) must be positive")


@dataclass(frozen=True)
class RxConfig:
    """Receiver configuration.

    ``candidates``
        Table of (width, cumulative per-bit drift) rational choices.
    ``offsets``
        The two sample offsets relative to each bit centre, given as
        ``(left, right)`` with ``left <= 0 <= right``.  The centre itself is
        always sampled too.
    ``reset_bound``
        A continuous LOW run whose length is strictly greater than this bound
        is a line reset.
    """

    candidates: tuple[Candidate, ...]
    offsets: tuple[Fraction, Fraction] = (Fraction(-1, 2), Fraction(1, 2))
    reset_bound: Fraction = Fraction(20)

    def __init__(
        self,
        candidates: Iterable[Candidate | tuple],
        offsets: Sequence = (-Fraction(1, 2), Fraction(1, 2)),
        reset_bound=Fraction(20),
    ) -> None:
        cand = tuple(c if isinstance(c, Candidate) else Candidate(*c) for c in candidates)
        if not cand:
            raise ValueError("at least one candidate parameter set is required")
        off = (_rational(offsets[0]), _rational(offsets[1]))
        if not (off[0] <= 0 <= off[1]):
            raise ValueError("offsets must be ordered (left <= 0 <= right)")
        bound = _rational(reset_bound)
        if bound <= 0:
            raise ValueError("reset_bound must be positive")
        object.__setattr__(self, "candidates", cand)
        object.__setattr__(self, "offsets", off)
        object.__setattr__(self, "reset_bound", bound)


# ---------------------------------------------------------------------------
# Result records
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BitSample:
    """One sample: the rational sample time and the observation cell it maps to."""

    time: Fraction
    cell: int
    level: int  # LOW / HIGH / MISSING


@dataclass(frozen=True)
class CandidateEvaluation:
    """The evidence produced by one candidate parameter set at one edge."""

    candidate: Candidate
    edge_cell: int
    samples: tuple[BitSample, ...]          # 30 samples, grouped per bit
    in_range: bool                          # every sample hit an observed cell
    variables: tuple[int, ...]              # distinct missing cells referenced
    values: tuple[int, ...]                 # feasible frame bit vectors
    definite_value: Optional[tuple[int, ...]]

    @property
    def ok(self) -> bool:
        return bool(self.values)

    def bytes(self) -> tuple[int, ...]:
        out = sorted({_bits_to_byte(v) for v in self.values})
        return tuple(out)


@dataclass(frozen=True)
class FrameEntry:
    """A byte supported by the whole observation segment."""

    edge_cell: int
    end_cell: int
    byte_values: tuple[int, ...]
    ambiguous: bool
    candidates: tuple[CandidateEvaluation, ...]

    @property
    def byte(self) -> Optional[int]:
        """The byte when the evidence is definite, otherwise ``None``."""
        return self.byte_values[0] if not self.ambiguous else None


@dataclass(frozen=True)
class ResetEvent:
    """A detected line reset."""

    start_cell: int
    end_cell: int          # exclusive
    length: Fraction       # end_cell - start_cell, exact cell-time length


@dataclass(frozen=True)
class Diagnostic:
    """Why a candidate at a falling edge was rejected (audit trail)."""

    edge_cell: int
    candidate: Candidate
    reason: str
    detail: str = ""


@dataclass(frozen=True)
class DecodeResult:
    frames: tuple[FrameEntry, ...]
    resets: tuple[ResetEvent, ...]
    diagnostics: tuple[Diagnostic, ...]

    @property
    def bytes(self) -> tuple[int, ...]:
        """Definite bytes only; ambiguous frames are skipped."""
        out: list[int] = []
        for f in self.frames:
            if not f.ambiguous:
                out.append(f.byte_values[0])
        return tuple(out)

    def render(self) -> str:
        """Human-readable rendering of bytes and ambiguity ranges."""
        parts: list[str] = []
        for f in self.frames:
            if f.ambiguous:
                vals = f.byte_values
                parts.append(f"[0x{vals[0]:02X}..0x{vals[-1]:02X}]")
            else:
                parts.append(f"0x{f.byte_values[0]:02X}")
        return " ".join(parts)


# ---------------------------------------------------------------------------
# Bit helpers
# ---------------------------------------------------------------------------

def _bits_to_byte(bits: Sequence[int]) -> int:
    value = 0
    for k in _DATA:
        if bits[k]:
            value |= 1 << (k - 1)
    return value


def _is_variable(literal) -> bool:
    """Missing-cell literals are negative ints; concrete levels are 0/1."""
    return isinstance(literal, int) and literal < 0


def _majority(literals: Sequence) -> Optional[int]:
    """Forced majority level of three literals, or ``None`` if not forced.

    Literal identity matters: the same missing-cell variable reached twice
    (e.g. centre and offset samples floor into one cell) carries a *single*
    level that appears in two slots.  Therefore ``(HIGH, m, m)`` is not forced
    HIGH -- choosing ``m = LOW`` gives two LOW votes.

    Three sample slots contain at most two distinct missing-cell variables, so
    exhaustive enumeration is trivial.
    """
    variables = {x for x in set(literals) if _is_variable(x)}
    names = tuple(sorted(variables))

    def all_assignments(pos: int, assignment: dict):
        if pos == len(names):
            yield dict(assignment)
            return
        for level in (LOW, HIGH):
            assignment[names[pos]] = level
            yield from all_assignments(pos + 1, assignment)
        assignment.pop(names[pos], None)

    outcomes = set()
    for assignment in all_assignments(0, {}):
        vals = [assignment[x] if _is_variable(x) else x for x in literals]
        outcomes.add(1 if sum(vals) >= 2 else 0)
    if len(outcomes) == 1:
        return next(iter(outcomes))
    return None


def _bit_literals(
    cells: Sequence[int],
    candidate: Candidate,
    edge_cell: int,
    bit_index: int,
    offsets: tuple[Fraction, Fraction],
) -> tuple[list, list[BitSample], bool]:
    """Collect the three literals and sample records for one bit."""
    centre = (
        edge_cell
        + (Fraction(bit_index) + Fraction(1, 2)) * candidate.width
        + bit_index * candidate.drift
    )
    times = (centre + offsets[0], centre, centre + offsets[1])
    literals: list = []
    records: list[BitSample] = []
    in_range = True
    n = len(cells)
    for t in times:
        idx = t.__floor__()  # exact integer floor for any rational time
        if idx < 0 or idx >= n:
            in_range = False
            literals.append(LOW)  # placeholder; in_range=False rejects anyway
            records.append(BitSample(time=t, cell=idx, level=MISSING))
            continue
        level = cells[idx]
        records.append(BitSample(time=t, cell=idx, level=level))
        literals.append(LOW if level == LOW else HIGH if level == HIGH else -idx - 1)
    return literals, records, in_range


def _eval_bit(literals: Sequence, assignment: dict) -> int:
    vals = [assignment[x] if _is_variable(x) else x for x in literals]
    return 1 if sum(vals) >= 2 else 0


# ---------------------------------------------------------------------------
# Frame evaluation
# ---------------------------------------------------------------------------

def _evaluate_candidate(
    cells: Sequence[int],
    candidate: Candidate,
    edge_cell: int,
    config: RxConfig,
) -> CandidateEvaluation:
    all_samples: list[BitSample] = []
    bit_literals: list[list] = []
    in_range = True
    variable_set: set[int] = set()

    for k in range(_BITS_PER_FRAME):
        lits, records, ok = _bit_literals(
            cells, candidate, edge_cell, k, config.offsets
        )
        in_range &= ok
        all_samples.extend(records)
        bit_literals.append(lits)
        for lit in lits:
            if _is_variable(lit):
                variable_set.add(lit)

    variables = tuple(sorted(variable_set))
    ev = CandidateEvaluation(
        candidate=candidate,
        edge_cell=edge_cell,
        samples=tuple(all_samples),
        in_range=in_range,
        variables=variables,
        values=(),
        definite_value=None,
    )
    if not in_range or len(variables) > _MAX_VARIABLES:
        return ev

    # Precompute forced bit levels where two concrete samples agree.
    forced = [_majority(lits) for lits in bit_literals]
    if forced[_START] == HIGH or forced[_STOP] == LOW:
        return ev  # start must be LOW and stop HIGH, contradicted outright

    feasible: list[tuple[int, ...]] = []
    assignment: dict = {}

    def partial_bit(literals: Sequence[int], assignment: dict) -> Optional[int]:
        """Majority using assigned variables only; ``None`` if still open."""
        low = high = 0
        for lit in literals:
            if _is_variable(lit):
                if lit not in assignment:
                    return None
                value = assignment[lit]
            else:
                value = lit
            if value == LOW:
                low += 1
            else:
                high += 1
        return HIGH if high >= 2 else LOW

    def dfs(pos: int) -> None:
        if pos == len(variables):
            bits = [_eval_bit(lits, assignment) for lits in bit_literals]
            if bits[_START] != LOW or bits[_STOP] != HIGH:
                return
            if sum(bits[1:9]) % 2 != 0:
                return
            feasible.append(tuple(bits))
            return
        name = variables[pos]
        for level in (LOW, HIGH):
            assignment[name] = level
            conflict = False
            for k, lits in enumerate(bit_literals):
                if name not in lits:
                    continue
                cur = partial_bit(lits, assignment)
                if cur is not None and forced[k] is not None and cur != forced[k]:
                    conflict = True
                    break
            if not conflict:
                dfs(pos + 1)
        del assignment[name]

    dfs(0)
    if not feasible:
        return ev

    definite = feasible[0] if all(v == feasible[0] for v in feasible[1:]) else None
    return CandidateEvaluation(
        candidate=candidate,
        edge_cell=edge_cell,
        samples=tuple(all_samples),
        in_range=True,
        variables=variables,
        values=tuple(feasible),
        definite_value=definite,
    )


# ---------------------------------------------------------------------------
# Reset detection
# ---------------------------------------------------------------------------

def _idle_before(
    cells: Sequence[int],
    edge_cell: int,
    width: Fraction,
    last_reset_end: Optional[int],
) -> bool:
    """Whether a full bit-width of continuous HIGH idle precedes *edge_cell*.

    Only required after a line reset.  A missing cell breaks the idle run.
    """
    if last_reset_end is None:
        return True
    span = edge_cell - last_reset_end
    if span < width:
        return False
    return all(cells[idx] == HIGH for idx in range(last_reset_end, edge_cell))


def _reset_run_starting_at(cells: Sequence[int], start: int, bound: Fraction):
    """Return the reset event when a qualifying LOW run begins at *start*."""
    n = len(cells)
    j = start
    while j < n and cells[j] == LOW:
        j += 1
    length = Fraction(j - start)
    if length > bound:
        return ResetEvent(start_cell=start, end_cell=j, length=length), j
    return None, j


# ---------------------------------------------------------------------------
# One-shot decoding
# ---------------------------------------------------------------------------

def _falling_edges(cells: Sequence[int]) -> list[int]:
    return [i for i in range(1, len(cells)) if cells[i - 1] == HIGH and cells[i] == LOW]


def decode_observation(cells: Iterable[int], config: RxConfig) -> DecodeResult:
    """Decode one complete observation.

    ``cells`` is a sequence of :data:`LOW`, :data:`HIGH` or :data:`MISSING`.

    Locking model
    -------------
    A falling edge is probed with every candidate parameter set. A region
    successfully locked as a frame is consumed wholesale and is exempt from
    reset detection, so a long LOW run made of legal zero data bits is not
    mistaken for a line reset. A LOW run longer than ``reset_bound`` in an
    unlocked region is a line reset; after it the receiver only re-locks once
    a full bit width of continuous idle HIGH has been observed.
    """
    raw = list(cells)
    for c in raw:
        if c not in _VALID_STATES:
            raise ValueError(f"illegal cell state {c!r}")

    diagnostics: list[Diagnostic] = []
    frames: list[FrameEntry] = []
    resets: list[ResetEvent] = []

    edges = _falling_edges(raw)
    edge_index = 0
    cursor = 0
    last_reset_end: Optional[int] = None

    while edge_index < len(edges):
        edge = edges[edge_index]
        edge_index += 1
        if edge < cursor:
            continue

        # An unlocked LOW run beginning at this edge: detect a line reset.
        if raw[edge] == LOW:
            event, _run_end = _reset_run_starting_at(
                raw, edge, config.reset_bound
            )
            if event is not None:
                resets.append(event)
                last_reset_end = event.end_cell
                cursor = event.end_cell
                continue

        accepted: list[CandidateEvaluation] = []
        latest_end = edge
        latest_locked = edge
        rejected_here: list[tuple[Candidate, str, str]] = []

        for cand in config.candidates:
            ev = _evaluate_candidate(raw, cand, edge, config)
            end_cell = (
                edge
                + _BITS_PER_FRAME * cand.width
                + _BITS_PER_FRAME * cand.drift
            )
            end_idx = end_cell.__floor__()
            if not ev.in_range:
                rejected_here.append(
                    (cand, "truncated", "frame leaves the observed window")
                )
                continue
            if not _idle_before(raw, edge, cand.width, last_reset_end):
                rejected_here.append(
                    (cand, "no_idle",
                     "no full-bit idle HIGH seen since last reset")
                )
                continue
            if not ev.ok:
                rejected_here.append(
                    (cand, "constraint",
                     "no shared-missing assignment yields a legal frame")
                )
                continue
            accepted.append(ev)
            if end_idx > latest_end:
                latest_end = end_idx
            # The frame physically locks through its last stop-bit sample;
            # a falling edge on the next cell is a new event, not overlap.
            stop_last_cell = ev.samples[-1].cell
            if stop_last_cell + 1 > latest_locked:
                latest_locked = stop_last_cell + 1

        for cand, reason, detail in rejected_here:
            diagnostics.append(Diagnostic(edge, cand, reason, detail))

        if not accepted:
            continue

        byte_sets = [ev.bytes() for ev in accepted]
        union = sorted({b for bs in byte_sets for b in bs})
        ambiguous = len(union) > 1 or any(ev.definite_value is None for ev in accepted)
        frames.append(
            FrameEntry(
                edge_cell=edge,
                end_cell=latest_end,
                byte_values=tuple(union),
                ambiguous=ambiguous,
                candidates=tuple(accepted),
            )
        )
        cursor = latest_locked

    return DecodeResult(
        frames=tuple(frames),
        resets=tuple(resets),
        diagnostics=tuple(diagnostics),
    )


# ---------------------------------------------------------------------------
# Streaming support
# ---------------------------------------------------------------------------

def stable_horizon(cells: Sequence[int]) -> int:
    """Index up to which decoding is stable for a growing observation.

    Appending new cells can only extend the trailing LOW run; everything at or
    before the start of that run can never become part of a reset later.  When
    the buffer does not end in LOW the whole buffered window is stable.
    """
    n = len(cells)
    if n == 0 or cells[-1] != LOW:
        return n
    i = n - 1
    while i > 0 and cells[i - 1] == LOW:
        i -= 1
    return i


class SerialReceiver:
    """Streaming wrapper around :func:`decode_observation`.

    Feed the observation in arbitrary segments with :meth:`feed`; call
    :meth:`read` after each segment (or at the end) to obtain the frames
    supported so far.  Frames are only published once they cannot be
    invalidated by future cells, so segmented feeding yields exactly the same
    frames as one-shot decoding of the concatenated observation.
    """

    def __init__(self, config: RxConfig) -> None:
        self.config = config
        self._buffer: list[int] = []
        self._published: list[FrameEntry] = []
        self._published_resets: list[ResetEvent] = []
        self._last_horizon = 0
        self._finished = False

    def feed(self, segment: Iterable[int]) -> "SerialReceiver":
        if self._finished:
            raise RuntimeError("receiver already finished")
        seg = list(segment)
        for c in seg:
            if c not in _VALID_STATES:
                raise ValueError(f"illegal cell state {c!r}")
        self._buffer.extend(seg)
        self._pump()
        return self

    def finish(self) -> DecodeResult:
        """Mark the observation complete and publish every supported frame."""
        self._finished = True
        result = decode_observation(self._buffer, self.config)
        self._published = list(result.frames)
        self._published_resets = list(result.resets)
        self._last_horizon = len(self._buffer)
        return result

    def read(self) -> DecodeResult:
        """Frames and resets stable under the cells fed so far."""
        return DecodeResult(
            frames=tuple(self._published),
            resets=tuple(self._published_resets),
            diagnostics=(),
        )

    @property
    def buffer(self) -> tuple[int, ...]:
        return tuple(self._buffer)

    def _pump(self) -> None:
        horizon = stable_horizon(self._buffer)
        if horizon <= self._last_horizon and self._published:
            return
        result = decode_observation(self._buffer[:horizon], self.config)
        # A frame whose last cell reaches the horizon edge is still fully
        # inside the stable region (the trailing LOW run starts at `horizon`).
        self._published = [
            f for f in result.frames if f.end_cell <= horizon
        ]
        self._published_resets = [
            r for r in result.resets if r.end_cell <= horizon
        ]
        self._last_horizon = horizon


# ---------------------------------------------------------------------------
# Reference: the deliberately wrong "fill per bit independently" decoder
# ---------------------------------------------------------------------------

def naive_independent_fill_decode(
    cells: Sequence[int], config: RxConfig, edge_cell: int, candidate: Candidate
) -> Optional[int]:
    """Decode one frame treating every missing sample as a private variable.

    This is the fallacy the problem asks us to catch: a missing cell reached
    from two samples (e.g. shared between adjacent bits) is filled separately
    for each use, which can fabricate a frame with legal start/stop and even
    parity that the shared-cell evidence does not support.

    Returns the fabricated byte, or ``None`` if even independent filling
    cannot satisfy the frame.
    """
    bit_values: list[Optional[int]] = []
    free_bits: list[int] = []
    for k in range(_BITS_PER_FRAME):
        lits, _records, ok = _bit_literals(
            cells, candidate, edge_cell, k, config.offsets
        )
        if not ok:
            return None
        low = sum(1 for x in lits if x == LOW)
        high = sum(1 for x in lits if x == HIGH)
        if low >= 2:
            bit_values.append(LOW)
        elif high >= 2:
            bit_values.append(HIGH)
        else:
            bit_values.append(None)
            free_bits.append(k)

    if bit_values[_START] == HIGH or bit_values[_STOP] == LOW:
        return None

    # Independently choose every free bit as if its missing samples were
    # private variables. The start free bit is forced LOW, the stop free bit
    # HIGH; the remaining free data/parity bits are picked to fabricate even
    # parity, ignoring that two "free" bits may share one physical cell.
    for k in free_bits:
        bit_values[k] = LOW
    if bit_values[_START] is None:
        bit_values[_START] = LOW
    if bit_values[_STOP] is None:
        bit_values[_STOP] = HIGH

    parity_free = bit_values[_PARITY] is None
    if bit_values[_PARITY] is None:
        bit_values[_PARITY] = LOW
    if sum(bit_values[1:9]) % 2 != 0:
        if parity_free:
            bit_values[_PARITY] = HIGH
        else:
            # A free data bit is flipped independently to repair parity --
            # legal for the per-bit filler even if it shares a missing cell
            # with another bit that was filled the other way.
            repairable = [k for k in free_bits if k in _DATA]
            if not repairable:
                return None
            bit_values[repairable[0]] = HIGH
    return _bits_to_byte(bit_values)
