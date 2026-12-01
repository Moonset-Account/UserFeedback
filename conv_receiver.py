"""Batched receiver/decoder for a memory-2 convolutional code.

The receiver accepts soft costs in transmission order, possibly in arbitrarily
small slices, and reconstructs the lowest-cost valid information bit sequence
for a whole frame.

Definitions used throughout the module
---------------------------------------
* ``transitions[s][u] == (next_state, output_bits)`` describes a 4-state
  (two memory bits) convolutional code.  ``output_bits`` is a tuple of bits,
  one per encoded/raw bit in the symbol.  All symbols therefore have
  ``n = len(output_bits)`` raw bits.
* The periodic puncture mask is applied to the *raw* code-bit index:
  raw bit ``i`` survives iff ``mask[i % len(mask)] == 1``.
* The surviving raw bits, in their original order, form the "punctured
  stream" of length ``K``.  The block interleaver is a permutation ``perm``
  of ``range(K)``: transmission index ``k`` carries punctured-stream bit
  ``perm[k]``.  ``None`` means the identity permutation.
* Costs are integer pairs ``(cost_for_bit_0, cost_for_bit_1)``.  A punctured
  bit is never received and costs nothing for either value.  Slices may end
  anywhere in the transmission stream, including between the two bits of one
  encoded symbol or in the middle of a puncture period.
* Frame termination is either:
    - ``"tail-biting"``: the start state is unknown but must equal the final
      state.  All four starts are considered and only closed paths count.
    - ``"terminated"``: the start and final states are fixed by the caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Sequence, Tuple

INF = float("inf")

_STATE_COUNT = 4  # two bits of memory

_TAIL_ALIASES = frozenset({"tail-biting", "tailbiting", "tb", "tail"})
_TERMINATED_ALIASES = frozenset(
    {"terminated", "termination", "normal", "standard", "fixed", "block"}
)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class ReceiverError(Exception):
    """Base class for receiver errors."""


class ConfigurationError(ReceiverError, ValueError):
    """A code table, puncture mask, interleaver or frame spec is invalid."""


class InvalidInputError(ReceiverError, ValueError):
    """A slice contained something other than integer cost pairs."""


class FrameIncompleteError(ReceiverError):
    """finalize() was called before all transmitted costs had arrived."""


class NoValidPathError(ReceiverError):
    """No frame-valid path gets a finite cost with the supplied observations."""


# ---------------------------------------------------------------------------
# Code table
# ---------------------------------------------------------------------------
class ConvolutionalCode:
    """A memory-2 (four-state) convolutional code transition table.

    Parameters
    ----------
    transitions:
        A sequence of four rows.  Row ``s`` has two entries, one for input
        bit 0 and one for input bit 1.  Each entry is
        ``(next_state, (out_bit, ...))``.  Every row must use the same number
        of output bits.
    """

    memory_bits = 2
    state_count = _STATE_COUNT

    def __init__(self, transitions: Sequence):
        try:
            rows = list(transitions)
        except TypeError as exc:  # pragma: no cover - defensive
            raise ConfigurationError("transitions must be a sequence of rows") from exc
        if len(rows) != _STATE_COUNT:
            raise ConfigurationError(
                f"a two-memory-bit code needs {_STATE_COUNT} states, got {len(rows)}"
            )

        normalized = []
        symbol_bits: Optional[int] = None
        for state, row in enumerate(rows):
            try:
                entries = list(row)
            except TypeError as exc:
                raise ConfigurationError(
                    f"state {state} row must contain two entries"
                ) from exc
            if len(entries) != 2:
                raise ConfigurationError(
                    f"state {state} must have exactly 2 input entries, got {len(entries)}"
                )
            out_row = []
            for input_bit, entry in enumerate(entries):
                try:
                    next_state, outputs = entry
                except (TypeError, ValueError) as exc:
                    raise ConfigurationError(
                        f"transition[{state}][{input_bit}] must be "
                        "(next_state, output_bits)"
                    ) from exc
                if type(next_state) is not int or not (0 <= next_state < _STATE_COUNT):
                    raise ConfigurationError(
                        f"transition[{state}][{input_bit}] has invalid next state "
                        f"{next_state!r}"
                    )
                try:
                    out_bits = tuple(outputs)
                except TypeError as exc:
                    raise ConfigurationError(
                        f"transition[{state}][{input_bit}] outputs must be iterable"
                    ) from exc
                if not out_bits:
                    raise ConfigurationError(
                        f"transition[{state}][{input_bit}] has no output bits"
                    )
                for bit in out_bits:
                    if type(bit) is not int or bit not in (0, 1):
                        raise ConfigurationError(
                            f"transition[{state}][{input_bit}] has an output bit "
                            f"{bit!r}; only integers 0/1 are allowed"
                        )
                if symbol_bits is None:
                    symbol_bits = len(out_bits)
                elif len(out_bits) != symbol_bits:
                    raise ConfigurationError(
                        "all symbols must have the same number of output bits "
                        f"({symbol_bits} != {len(out_bits)})"
                    )
                out_row.append((next_state, out_bits))
            normalized.append(tuple(out_row))
        self._transitions = tuple(normalized)
        assert symbol_bits is not None
        self._symbol_bits = symbol_bits

    @property
    def transitions(self) -> Tuple[Tuple[Tuple[int, Tuple[int, ...]], ...], ...]:
        return self._transitions

    @property
    def symbol_bits(self) -> int:
        """Number of raw encoded bits produced per information bit."""
        return self._symbol_bits

    def transition(self, state: int, input_bit: int) -> Tuple[int, Tuple[int, ...]]:
        if type(state) is not int or not (0 <= state < _STATE_COUNT):
            raise ConfigurationError(f"invalid state {state!r}")
        if type(input_bit) is not int or input_bit not in (0, 1):
            raise ConfigurationError(f"invalid input bit {input_bit!r}")
        return self._transitions[state][input_bit]

    def encode(self, info_bits: Iterable[int], start_state: int = 0):
        """Return ``(raw_bits, end_state)`` for the given information bits."""
        if type(start_state) is not int or not (0 <= start_state < _STATE_COUNT):
            raise ConfigurationError(f"invalid start state {start_state!r}")
        state = start_state
        raw = []
        for index, bit in enumerate(info_bits):
            if type(bit) is not int or bit not in (0, 1):
                raise ConfigurationError(
                    f"information bit {index} is {bit!r}; only integers 0/1 are allowed"
                )
            state, outputs = self._transitions[state][bit]
            raw.extend(outputs)
        return raw, state


# ---------------------------------------------------------------------------
# Input normalization helpers
# ---------------------------------------------------------------------------
def _normalize_code(code) -> ConvolutionalCode:
    return code if isinstance(code, ConvolutionalCode) else ConvolutionalCode(code)


def _normalize_puncture(pattern) -> Tuple[int, ...]:
    if isinstance(pattern, str):
        stripped = "".join(pattern.split())
        if not stripped:
            raise ConfigurationError("puncture pattern must not be empty")
        values = []
        for char in stripped:
            if char not in ("0", "1"):
                raise ConfigurationError(
                    f"puncture pattern string may only contain 0/1, got {char!r}"
                )
            values.append(int(char))
        pattern = values
    try:
        values = list(pattern)
    except TypeError as exc:
        raise ConfigurationError(
            "puncture pattern must be a sequence of 0/1 values"
        ) from exc
    if not values:
        raise ConfigurationError("puncture pattern must not be empty")
    normalized = []
    for index, value in enumerate(values):
        if type(value) is int and value in (0, 1):
            normalized.append(value)
        else:
            raise ConfigurationError(
                f"puncture mask entry {index} is {value!r}; only integers 0/1 "
                "are allowed"
            )
    # An all-zero mask is degenerate but coherent: the frame transmits no
    # bits, costs nothing for either value and the decoder returns the
    # lexicographically smallest valid path.
    return tuple(normalized)


def _normalize_interleaver(interleaver, expected_length: int) -> Tuple[int, ...]:
    if interleaver is None:
        return tuple(range(expected_length))
    try:
        perm = list(interleaver)
    except TypeError as exc:
        raise ConfigurationError(
            "interleaver must be a permutation of range(K) or None"
        ) from exc
    if len(perm) != expected_length:
        raise ConfigurationError(
            f"interleaver has length {len(perm)}, expected {expected_length} "
            "(the number of surviving bits)"
        )
    for index, value in enumerate(perm):
        if type(value) is not int or not (0 <= value < expected_length):
            raise ConfigurationError(
                f"interleaver entry {index} is {value!r}; expected an integer in "
                f"range({expected_length})"
            )
    if sorted(perm) != list(range(expected_length)):
        raise ConfigurationError("interleaver must be a permutation of range(K)")
    return tuple(perm)


def _normalize_mode(mode) -> str:
    if not isinstance(mode, str):
        raise ConfigurationError("termination mode must be a string")
    key = mode.strip().lower().replace("_", "-")
    if key in _TAIL_ALIASES:
        return "tail-biting"
    if key in _TERMINATED_ALIASES:
        return "terminated"
    raise ConfigurationError(
        f"unknown termination mode {mode!r}; use 'tail-biting' or 'terminated'"
    )


def _normalize_cost_pair(pair, index: int) -> Tuple[int, int]:
    try:
        c0, c1 = pair
    except (TypeError, ValueError) as exc:
        raise InvalidInputError(
            f"cost item {index} is {pair!r}; expected a pair (cost_for_0, cost_for_1)"
        ) from exc
    for label, value in (("cost_for_0", c0), ("cost_for_1", c1)):
        if type(value) is not int:
            raise InvalidInputError(
                f"{label} of cost item {index} is {value!r}; integers are required"
            )
    return c0, c1


def build_block_interleaver(rows: int, cols: int) -> Tuple[int, ...]:
    """Return a row-write/column-read block interleaver permutation.

    The punctured stream (length ``rows * cols``) is written row by row and
    read column by column.  The returned tuple can be passed directly as the
    ``interleaver`` argument; it maps transmission index to stream index.
    """
    if type(rows) is not int or type(cols) is not int or rows <= 0 or cols <= 0:
        raise ConfigurationError("rows and cols must be positive integers")
    perm = [0] * (rows * cols)
    for c in range(cols):
        for r in range(rows):
            perm[c * rows + r] = r * cols + c
    return tuple(perm)


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DecodeResult:
    """The outcome of decoding one frame.

    Attributes
    ----------
    info_bits:
        One lowest-cost valid information sequence.  When several sequences tie,
        the lexicographically smallest one is returned.
    definite:
        ``definite[i]`` is true iff information bit ``i`` has the same value in
        *every* valid sequence achieving the minimum total cost.
    cost:
        Minimum total cost (sum of the observed per-bit costs along a valid
        path).
    start_state, end_state:
        End points of the returned path.  For tail-biting frames they are equal;
        for terminated frames they are the caller-supplied states.
    """

    info_bits: Tuple[int, ...]
    definite: Tuple[bool, ...]
    cost: int
    start_state: int
    end_state: int

    @property
    def info_string(self) -> str:
        return "".join(str(bit) for bit in self.info_bits)

    @property
    def ambiguous_indices(self) -> Tuple[int, ...]:
        return tuple(i for i, flag in enumerate(self.definite) if not flag)


# ---------------------------------------------------------------------------
# Receiver
# ---------------------------------------------------------------------------
class FrameReceiver:
    """Incremental receiver for one convolutionally encoded frame.

    Parameters
    ----------
    code:
        A :class:`ConvolutionalCode` or a raw four-row transition table.
    puncture:
        Periodic puncture mask over raw code-bit indices (0 = punctured).
        Strings such as ``"1011"`` are accepted.
    interleaver:
        Block interleaver permutation of length ``K`` (transmission index ->
        punctured-stream index), or ``None`` for the identity.
    info_len:
        Number of information bits in the frame.
    termination:
        ``"tail-biting"`` (start unknown but equal to final state) or
        ``"terminated"`` (fixed start/end).
    start_state, end_state:
        Required for ``"terminated"``; must be omitted/``None`` for
        tail-biting.

    Slices are supplied with :meth:`feed` in transmission order.  Each slice
    is an iterable of integer ``(cost_for_0, cost_for_1)`` pairs.  A slice may
    split the stream at any bit boundary.
    """

    def __init__(
        self,
        code,
        puncture,
        interleaver,
        info_len: int,
        termination: str = "tail-biting",
        start_state: Optional[int] = None,
        end_state: Optional[int] = None,
    ):
        self.code = _normalize_code(code)
        if type(info_len) is not int or info_len <= 0:
            raise ConfigurationError(
                f"info_len must be a positive integer, got {info_len!r}"
            )
        self.info_len = info_len
        self.puncture = _normalize_puncture(puncture)
        self.mode = _normalize_mode(termination)

        self._raw_len = self.info_len * self.code.symbol_bits
        self._survivors = tuple(
            raw_index
            for raw_index in range(self._raw_len)
            if self.puncture[raw_index % len(self.puncture)] == 1
        )
        self.expected_cost_count = len(self._survivors)
        self.interleaver = _normalize_interleaver(
            interleaver, self.expected_cost_count
        )

        if self.mode == "terminated":
            if start_state is None or end_state is None:
                raise ConfigurationError(
                    "terminated frames require both start_state and end_state"
                )
            for name, value in (("start_state", start_state), ("end_state", end_state)):
                if type(value) is not int or not (0 <= value < _STATE_COUNT):
                    raise ConfigurationError(
                        f"{name} must be an integer in range({_STATE_COUNT}), "
                        f"got {value!r}"
                    )
            self.start_state = start_state
            self.end_state = end_state
        else:
            if start_state is not None or end_state is not None:
                raise ConfigurationError(
                    "tail-biting frames have an unknown start state; "
                    "do not pass start_state/end_state"
                )
            self.start_state = None
            self.end_state = None

        self._costs = []
        self._result: Optional[DecodeResult] = None

    # -- receiving -----------------------------------------------------
    def feed(self, costs: Iterable[Tuple[int, int]]) -> None:
        """Append a slice of per-transmitted-bit cost pairs.

        A slice may be empty and may end anywhere, including inside an encoded
        symbol or inside a puncture period.
        """
        if self._result is not None:
            raise InvalidInputError(
                "frame was already finalized; call reset() before feeding more costs"
            )
        try:
            iterator = iter(costs)
        except TypeError as exc:
            raise InvalidInputError("feed() expects an iterable of cost pairs") from exc
        pending = []
        for item in iterator:
            if len(self._costs) + len(pending) >= self.expected_cost_count:
                raise InvalidInputError(
                    f"received more than the expected {self.expected_cost_count} "
                    "cost pairs for this frame"
                )
            pending.append(
                _normalize_cost_pair(item, len(self._costs) + len(pending))
            )
        # All items in the slice validated; only now commit, so a rejected
        # slice cannot leave the receiver partially updated.
        self._costs.extend(pending)

    @property
    def received_cost_count(self) -> int:
        return len(self._costs)

    def reset(self) -> None:
        """Discard received costs and prepare for a new frame."""
        self._costs = []
        self._result = None

    # -- decoding -----------------------------------------------------
    def finalize(self) -> DecodeResult:
        """Decode the frame.  Raises if any transmitted cost has not arrived."""
        if self._result is None:
            if len(self._costs) != self.expected_cost_count:
                raise FrameIncompleteError(
                    f"received {len(self._costs)} of {self.expected_cost_count} "
                    "transmitted cost pairs"
                )
            self._result = self._decode()
        return self._result

    def _build_raw_costs(self):
        raw_costs = [(0, 0)] * self._raw_len
        for transmission_index, stream_index in enumerate(self.interleaver):
            raw_index = self._survivors[stream_index]
            raw_costs[raw_index] = self._costs[transmission_index]
        return raw_costs

    def _branch_costs(self):
        raw_costs = self._build_raw_costs()
        symbol_bits = self.code.symbol_bits
        # branch[t][state][input] = cost of the emitted symbol
        branch = []
        for t in range(self.info_len):
            base = t * symbol_bits
            table = []
            for state in range(_STATE_COUNT):
                row = []
                for input_bit in (0, 1):
                    next_state, outputs = self.code.transition(state, input_bit)
                    total = 0
                    for offset, out_bit in enumerate(outputs):
                        pair = raw_costs[base + offset]
                        total += pair[out_bit]
                    row.append(total)
                table.append(tuple(row))
            branch.append(tuple(table))
        return branch

    def _decode(self) -> DecodeResult:
        branch = self._branch_costs()
        length = self.info_len
        code = self.code

        # Forward metrics from each possible start state.  Computing one table
        # per start keeps the start state of every path fixed, which is what
        # tail-biting requires.
        forward = {}
        for start in range(_STATE_COUNT):
            f = [[INF] * _STATE_COUNT for _ in range(length + 1)]
            f[0][start] = 0
            for t in range(length):
                f_t = f[t]
                f_next = f[t + 1]
                for state in range(_STATE_COUNT):
                    base_cost = f_t[state]
                    if base_cost == INF:
                        continue
                    for input_bit in (0, 1):
                        next_state = code.transition(state, input_bit)[0]
                        candidate = base_cost + branch[t][state][input_bit]
                        if candidate < f_next[next_state]:
                            f_next[next_state] = candidate
            forward[start] = f

        if self.mode == "terminated":
            start = self.start_state
            end = self.end_state
            best = forward[start][length][end]
            if best == INF:
                raise NoValidPathError(
                    "no path with finite cost connects the requested start and "
                    "end states"
                )
            optimal_starts = (start,)
        else:
            # A tail-biting path must close: final state == initial state.
            closed = {
                start: forward[start][length][start]
                for start in range(_STATE_COUNT)
            }
            finite = [cost for cost in closed.values() if cost != INF]
            if not finite:
                raise NoValidPathError(
                    "no closed tail-biting path with a finite cost exists"
                )
            best = min(finite)
            optimal_starts = tuple(
                start for start in range(_STATE_COUNT) if closed[start] == best
            )

        # Backward metrics, fixed to the end state of each optimal start.
        backward = {}
        for start in optimal_starts:
            end = self.end_state if self.mode == "terminated" else start
            b = [[INF] * _STATE_COUNT for _ in range(length + 1)]
            for state in range(_STATE_COUNT):
                b[length][state] = 0 if state == end else INF
            for t in range(length - 1, -1, -1):
                b_next = b[t + 1]
                b_t = b[t]
                for state in range(_STATE_COUNT):
                    value = INF
                    for input_bit in (0, 1):
                        next_state = code.transition(state, input_bit)[0]
                        remainder = b_next[next_state]
                        if remainder == INF:
                            continue
                        candidate = branch[t][state][input_bit] + remainder
                        if candidate < value:
                            value = candidate
                    b_t[state] = value
            backward[start] = b

        # A transition lies on some globally optimal valid path exactly when
        # forward + branch + backward == best.  Union over all optimal starts
        # gives every bit value that appears in any tied solution.
        possible = [set() for _ in range(length)]
        for start in optimal_starts:
            f = forward[start]
            b = backward[start]
            for t in range(length):
                for state in range(_STATE_COUNT):
                    base = f[t][state]
                    if base == INF:
                        continue
                    for input_bit in (0, 1):
                        next_state = code.transition(state, input_bit)[0]
                        remainder = b[t + 1][next_state]
                        if remainder == INF:
                            continue
                        if base + branch[t][state][input_bit] + remainder == best:
                            possible[t].add(input_bit)

        for t, values in enumerate(possible):
            if not values:  # pragma: no cover - an internal consistency guard
                raise ReceiverError(
                    f"internal error: no optimal transition found at bit {t}"
                )

        definite = tuple(len(values) == 1 for values in possible)

        # Reconstruct the lexicographically smallest optimal sequence.  At each
        # position, the smallest input bit that can still complete optimally is
        # chosen for each optimal start; the best such sequence across starts
        # wins.
        canonical_bits = None
        canonical_start = None
        for start in optimal_starts:
            f = forward[start]
            b = backward[start]
            state = start
            bits = []
            complete = True
            for t in range(length):
                chosen = None
                for input_bit in (0, 1):
                    next_state = code.transition(state, input_bit)[0]
                    remainder = b[t + 1][next_state]
                    if (
                        f[t][state] != INF
                        and remainder != INF
                        and f[t][state] + branch[t][state][input_bit] + remainder
                        == best
                    ):
                        chosen = input_bit
                        state = next_state
                        break
                if chosen is None:  # pragma: no cover - internal guard
                    complete = False
                    break
                bits.append(chosen)
            if complete:
                candidate = tuple(bits)
                if canonical_bits is None or candidate < canonical_bits:
                    canonical_bits = candidate
                    canonical_start = start

        if canonical_bits is None:  # pragma: no cover - internal guard
            raise ReceiverError("internal error: could not reconstruct a solution")

        if self.mode == "terminated":
            result_start = self.start_state
            result_end = self.end_state
        else:
            result_start = canonical_start
            result_end = canonical_start

        return DecodeResult(
            info_bits=canonical_bits,
            definite=definite,
            cost=best,
            start_state=result_start,
            end_state=result_end,
        )


def decode_frame(
    code,
    puncture,
    interleaver,
    costs: Iterable[Tuple[int, int]],
    info_len: int,
    termination: str = "tail-biting",
    start_state: Optional[int] = None,
    end_state: Optional[int] = None,
) -> DecodeResult:
    """One-shot convenience wrapper around :class:`FrameReceiver`."""
    receiver = FrameReceiver(
        code,
        puncture,
        interleaver,
        info_len,
        termination=termination,
        start_state=start_state,
        end_state=end_state,
    )
    receiver.feed(costs)
    return receiver.finalize()


__all__ = [
    "ConvolutionalCode",
    "DecodeResult",
    "FrameReceiver",
    "ReceiverError",
    "ConfigurationError",
    "InvalidInputError",
    "FrameIncompleteError",
    "NoValidPathError",
    "build_block_interleaver",
    "decode_frame",
]
