"""Frequency-table compiler for integer cumulative-frequency encoders.

The module turns per-context token counts into integer frequency rows laid out
over one fixed token order.  Every row sums to a fixed total frequency ``N``
and exposes:

* ``symbol -> [start, end)`` interval mapping (``FrequencyRow.interval``),
* integer cumulative code ``position -> symbol`` reverse lookup
  (``FrequencyRow.lookup``).

Contexts that are declared to share a table have their counts merged and a
single frequency vector is chosen by exact integer optimization:

    maximize   product_i f_i ** c_i          (c_i = merged observed counts)
    subject to sum_i f_i = N,
               f_i >= 1 for every appeared token (c_i > 0),
               f_i = 0  for every disabled token.

The factor ``N ** (-sum c_i)`` from the encoding probabilities is constant,
so maximizing the observed-sequence encoding-probability product is exactly
the above integer program.  Exact ties are resolved by the lexicographically
smallest frequency vector in fixed token order.

All marginal-gain comparisons use exact integer cross multiplication (no
floating-point decision); a float screen is only a fast path that falls back
to the exact comparison whenever the gap is close.
"""

from __future__ import annotations

import heapq
import math
from bisect import bisect_right
from dataclasses import dataclass
from operator import index as operator_index
from typing import Any, Hashable, Iterable, Mapping, Sequence

__all__ = [
    "FreqCompilerError",
    "SpecError",
    "UnrepresentableError",
    "Interval",
    "FrequencyRow",
    "CompiledFrequencyTables",
    "Allocation",
    "compile_frequency_tables",
    "compile_row",
    "optimize_allocation",
    "allocate_frequencies",
    "check_representable",
    "is_representable",
    "symbol_to_interval",
    "interval_to_symbol",
]

Symbol = Hashable
ContextId = Hashable
TableId = Hashable
CountsLike = "Mapping[Symbol, int] | Sequence[int]"
SharingSpec = "Mapping[ContextId, TableId] | Mapping[TableId, Sequence[ContextId]] | Sequence[Sequence[ContextId]]"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class FreqCompilerError(Exception):
    """Base class for all frequency-compiler failures."""


class SpecError(FreqCompilerError):
    """The supplied vocabulary / counts / sharing specification is invalid."""


class UnrepresentableError(FreqCompilerError):
    """The constraints cannot be represented with the fixed total budget.

    The canonical case is an appeared-token count larger than the budget:
    every appeared token needs at least one of the ``N`` integer cells.
    The compiler raises this *before* constructing any code-table row.
    """


# ---------------------------------------------------------------------------
# Value objects
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Interval:
    """Half-open integer interval ``[start, end)`` occupied by one symbol."""

    symbol: Symbol
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def frequency(self) -> int:
        return self.end - self.start

    def contains(self, position: int) -> bool:
        return self.start <= position < self.end


class FrequencyRow:
    """One compiled integer cumulative-frequency row over a fixed vocabulary.

    Parameters
    ----------
    vocab:
        Symbols in fixed token order.
    frequencies:
        Integer frequency per vocab entry; ``sum(frequencies) == total``.
    total:
        Fixed total frequency / encoder denominator ``N``.
    merged_counts:
        The merged observed counts that drove the optimization (audit only).
    disabled:
        Symbols forced to frequency zero.
    table_id / context_ids:
        Provenance: the sharing table id and the contexts merged into it.
    """

    def __init__(
        self,
        vocab: Sequence[Symbol],
        frequencies: Sequence[int],
        total: int,
        *,
        merged_counts: Sequence[int] | None = None,
        disabled: Iterable[Symbol] = (),
        table_id: TableId | None = None,
        context_ids: Sequence[ContextId] = (),
    ) -> None:
        self._vocab: tuple[Symbol, ...] = tuple(vocab)
        self._freq: tuple[int, ...] = tuple(int(f) for f in frequencies)
        self._total = _as_int(total, "total")
        if self._total <= 0:
            raise SpecError("total frequency must be a positive integer")
        if len(self._freq) != len(self._vocab):
            raise SpecError(
                f"frequencies length {len(self._freq)} != vocab length "
                f"{len(self._vocab)}"
            )
        if any(f < 0 for f in self._freq):
            raise SpecError("frequencies must be non-negative")
        if sum(self._freq) != self._total:
            raise SpecError(
                f"frequency sum {sum(self._freq)} != fixed total {self._total}"
            )

        self._disabled: frozenset[Symbol] = frozenset(disabled)
        self._table_id = table_id
        self._context_ids: tuple[ContextId, ...] = tuple(context_ids)
        if merged_counts is None:
            self._merged_counts: tuple[int, ...] = tuple(0 for _ in self._vocab)
        else:
            self._merged_counts = tuple(int(c) for c in merged_counts)
            if len(self._merged_counts) != len(self._vocab):
                raise SpecError("merged_counts length does not match vocab")

        # Cumulative start offsets: starts[i] = sum_{j < i} frequencies[j].
        starts: list[int] = []
        acc = 0
        for f in self._freq:
            starts.append(acc)
            acc += f
        self._starts: tuple[int, ...] = tuple(starts)
        # Full boundary vector of length V+1: boundaries[i] is the start of
        # symbol i and boundaries[V] == total.
        self._boundaries: tuple[int, ...] = self._starts + (acc,)
        self._index: dict[Symbol, int] = {s: i for i, s in enumerate(self._vocab)}

    # -- basic properties --------------------------------------------------

    @property
    def vocab(self) -> tuple[Symbol, ...]:
        """Symbols in fixed token order."""
        return self._vocab

    @property
    def symbols(self) -> tuple[Symbol, ...]:
        return self._vocab

    @property
    def frequencies(self) -> tuple[int, ...]:
        """Per-symbol integer frequencies in token order."""
        return self._freq

    @property
    def total(self) -> int:
        """Fixed total frequency ``N`` (sum of frequencies)."""
        return self._total

    @property
    def cumulative(self) -> tuple[int, ...]:
        """Cumulative start offset of each symbol (encoder ``cum_freq``)."""
        return self._starts

    @property
    def boundaries(self) -> tuple[int, ...]:
        """Length ``V+1`` cumulative boundaries ``[0, cum_1, ..., N]``."""
        return self._boundaries

    @property
    def merged_counts(self) -> tuple[int, ...]:
        """Merged observed counts used to select this row."""
        return self._merged_counts

    @property
    def disabled(self) -> frozenset[Symbol]:
        """Symbols forced to zero frequency."""
        return self._disabled

    @property
    def table_id(self) -> TableId | None:
        return self._table_id

    @property
    def context_ids(self) -> tuple[ContextId, ...]:
        """Contexts whose counts were merged into this row."""
        return self._context_ids

    def __len__(self) -> int:
        return len(self._vocab)

    def __repr__(self) -> str:
        return (
            f"FrequencyRow(table_id={self._table_id!r}, total={self._total}, "
            f"frequencies={self._freq!r})"
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FrequencyRow):
            return NotImplemented
        return (
            self._vocab == other._vocab
            and self._freq == other._freq
            and self._total == other._total
        )

    def __hash__(self) -> int:  # pragma: no cover - rows are identity-ish
        return hash((self._vocab, self._freq, self._total))

    # -- symbol -> interval ------------------------------------------------

    def index_of(self, symbol: Symbol) -> int:
        """Return the fixed-order index of ``symbol``."""
        try:
            return self._index[symbol]
        except KeyError:
            raise KeyError(f"symbol {symbol!r} is not in the vocabulary") from None

    def frequency_of(self, symbol: Symbol) -> int:
        return self._freq[self.index_of(symbol)]

    def cumulative_of(self, symbol: Symbol) -> int:
        """Integer cumulative start boundary of ``symbol``."""
        return self._starts[self.index_of(symbol)]

    def interval(self, symbol: Symbol) -> Interval:
        """Return the half-open ``[start, end)`` interval for ``symbol``."""
        i = self.index_of(symbol)
        start = self._starts[i]
        return Interval(symbol, start, start + self._freq[i])

    # Descriptive aliases for the symbol -> interval interface.
    symbol_interval = interval
    interval_for_symbol = interval
    def symbol_to_interval(self, symbol: Symbol) -> tuple[int, int]:
        """Return ``(start, end)`` for ``symbol``."""
        iv = self.interval(symbol)
        return iv.start, iv.end

    def interval_map(self) -> dict[Symbol, Interval]:
        """Mapping every vocab symbol to its :class:`Interval`."""
        return {s: self.interval(s) for s in self._vocab}

    def iter_intervals(self) -> Iterable[Interval]:
        """Yield :class:`Interval` objects in fixed token order."""
        for i, symbol in enumerate(self._vocab):
            yield Interval(symbol, self._starts[i], self._starts[i] + self._freq[i])

    # -- reverse lookup: integer cumulative code -> symbol ------------------

    def symbol_at(self, position: int) -> Symbol:
        """Reverse lookup: map an integer code in ``[0, total)`` to a symbol.

        Empty (zero-frequency) intervals are skipped automatically: a code on
        a shared boundary belongs to the interval that starts there.
        """
        p = _as_int(position, "position")
        if p < 0 or p >= self._total:
            raise IndexError(
                f"cumulative position {p} is outside the row range [0, {self._total})"
            )
        # bisect_right on the V+1 boundaries gives the interval whose left
        # boundary is the last one <= p; duplicate boundaries (empty cells)
        # are handled correctly.
        i = bisect_right(self._boundaries, p) - 1
        return self._vocab[i]

    # Descriptive aliases for the reverse-lookup interface.
    lookup = symbol_at
    reverse_lookup = symbol_at
    interval_to_symbol = symbol_at
    decode = symbol_at

    def reverse_table(self) -> tuple[Symbol, ...]:
        """Expand the row into ``total`` entries: ``reverse_table[p]`` is the
        symbol owning cumulative code ``p``.

        This is the explicit integer reverse-lookup table; it is O(N) and is
        intended for the small-budget regime used to verify close schemes.
        """
        out: list[Symbol] = []
        for symbol, f in zip(self._vocab, self._freq):
            out.extend([symbol] * f)
        return tuple(out)

    def encoder_arguments(self) -> tuple[tuple[int, ...], tuple[int, ...], int]:
        """Return ``(cumulative_starts, frequencies, total)`` for an
        integer cumulative-frequency encoder."""
        return self._starts, self._freq, self._total

    def to_record(self) -> dict[str, Any]:
        """JSON-friendly-ish record (symbols are passed through unchanged)."""
        return {
            "table_id": self._table_id,
            "context_ids": list(self._context_ids),
            "vocab": list(self._vocab),
            "frequencies": list(self._freq),
            "cumulative": list(self._starts),
            "boundaries": list(self._boundaries),
            "total": self._total,
            "merged_counts": list(self._merged_counts),
            "disabled": list(self._disabled),
        }


class CompiledFrequencyTables:
    """Result of :func:`compile_frequency_tables`.

    Holds one :class:`FrequencyRow` per sharing unit (one per shared table
    group or standalone context), in deterministic first-appearance order.
    """

    def __init__(
        self,
        vocab: Sequence[Symbol],
        total: int,
        rows: Sequence[FrequencyRow],
        context_to_row: Mapping[ContextId, FrequencyRow],
    ) -> None:
        self._vocab = tuple(vocab)
        self._total = total
        self._rows: tuple[FrequencyRow, ...] = tuple(rows)
        self._context_to_row: dict[ContextId, FrequencyRow] = dict(context_to_row)
        # Index user-facing table ids.  A table id normally identifies one
        # sharing unit (and, for standalone contexts, equals the context id);
        # keep lists so a pathological id collision is reported instead of
        # silently shadowing a row.
        self._table_to_rows: dict[TableId, list[FrequencyRow]] = {}
        for row in self._rows:
            if row.table_id is not None:
                self._table_to_rows.setdefault(row.table_id, []).append(row)

    @property
    def vocab(self) -> tuple[Symbol, ...]:
        return self._vocab

    @property
    def total(self) -> int:
        return self._total

    @property
    def rows(self) -> tuple[FrequencyRow, ...]:
        """Compiled rows in first-context-appearance order."""
        return self._rows

    def __len__(self) -> int:
        return len(self._rows)

    def __iter__(self):
        return iter(self._rows)

    def __contains__(self, context_id: object) -> bool:
        return context_id in self._context_to_row

    def row_for(self, context_id: ContextId) -> FrequencyRow:
        """Return the row (shared table) used by ``context_id``."""
        try:
            return self._context_to_row[context_id]
        except KeyError:
            raise KeyError(f"unknown context id {context_id!r}") from None

    # Context-indexed alias.
    def __getitem__(self, context_id: ContextId) -> FrequencyRow:
        return self.row_for(context_id)

    def table_for(self, table_id: TableId) -> FrequencyRow:
        """Return the row carrying the given sharing table id.

        Standalone rows are indexed by their context id.  If the id is shared
        by multiple rows (a user id collision), raise :class:`FreqCompilerError`
        and direct the caller to :meth:`row_for`.
        """
        matches = self._table_to_rows.get(table_id)
        if not matches:
            raise KeyError(f"unknown table id {table_id!r}")
        if len(matches) > 1:
            raise FreqCompilerError(
                f"table id {table_id!r} is used by multiple rows; use "
                "row_for(context_id) to select a specific context's row"
            )
        return matches[0]

    def context_ids(self) -> tuple[ContextId, ...]:
        return tuple(self._context_to_row)

    def to_records(self) -> list[dict[str, Any]]:
        return [row.to_record() for row in self._rows]


# ---------------------------------------------------------------------------
# Exact marginal comparison and the integer allocation optimizer
# ---------------------------------------------------------------------------

def _as_int(value: Any, what: str) -> int:
    """Coerce integer-like values strictly (rejects floats/strings)."""
    try:
        return operator_index(value)
    except TypeError:
        raise SpecError(f"{what} must be an integer, got {type(value).__name__}") from None


def _cmp_marginal_exact(
    count_i: int, freq_i: int, count_j: int, freq_j: int
) -> int:
    """Compare marginal log-gains exactly.

    The marginal gain of adding one cell to token ``i`` at current frequency
    ``f_i`` is ``c_i * log((f_i+1)/f_i)``.  Comparing two gains is equivalent
    to comparing ``((f_i+1)/f_i) ** c_i``, which reduces to an exact integer
    cross multiplication::

        (f_i + 1)**c_i * f_j**c_j  vs  (f_j + 1)**c_j * f_i**c_i

    Returns ``1`` if gain_i > gain_j, ``-1`` if less, ``0`` if exactly equal.
    """
    left = pow(freq_i + 1, count_i) * pow(freq_j, count_j)
    right = pow(freq_j + 1, count_j) * pow(freq_i, count_i)
    if left > right:
        return 1
    if left < right:
        return -1
    return 0


def _cmp_marginal(count_i: int, freq_i: int, count_j: int, freq_j: int) -> int:
    """Exact marginal comparison with a conservative float fast path.

    The float screen only decides when the relative gap is far larger than
    floating-point error; anything close is resolved by
    :func:`_cmp_marginal_exact` so close schemes are never mis-ranked by
    rounding.
    """
    if count_i == 0 and count_j == 0:
        return 0
    # Float screen using log1p for accuracy at large frequencies.
    g_i = 0.0 if count_i == 0 else count_i * math.log1p(1.0 / freq_i)
    g_j = 0.0 if count_j == 0 else count_j * math.log1p(1.0 / freq_j)
    scale = max(abs(g_i), abs(g_j), 1e-300)
    if abs(g_i - g_j) > 1e-12 * scale:
        return 1 if g_i > g_j else -1
    return _cmp_marginal_exact(count_i, freq_i, count_j, freq_j)


class _MarginalHead:
    """Heap entry: the next marginal increment for one token."""

    __slots__ = ("index", "count", "freq")

    def __init__(self, index: int, count: int, freq: int) -> None:
        self.index = index
        self.count = count
        self.freq = freq

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, _MarginalHead):
            return NotImplemented
        cmp = _cmp_marginal(self.count, self.freq, other.count, other.freq)
        if cmp != 0:
            # heapq is a min-heap: the entry with the LARGER marginal gain
            # must sort first, so it compares "less".
            return cmp > 0
        # Exact tie -> lexicographically smallest final vector is obtained by
        # spending the tied cell on the LATER token (larger index), keeping
        # earlier coordinates as small as possible.
        return self.index > other.index


@dataclass(frozen=True, slots=True)
class Allocation:
    """Result of optimizing one merged count vector."""

    frequencies: tuple[int, ...]
    merged_counts: tuple[int, ...]
    total: int
    objective_product: int  # product_i f_i ** c_i (exact; 0**0 treated as 1)


def representability_issue(
    merged_counts: Sequence[int],
    total: int,
    disabled_indices: frozenset[int] | set[int] = frozenset(),
) -> str | None:
    """Return a human-readable reason the constraints are impossible, else None."""
    counts = tuple(int(c) for c in merged_counts)
    if total <= 0:
        return f"fixed total frequency must be positive, got {total}"
    conflict = [
        i for i, c in enumerate(counts) if i in disabled_indices and c > 0
    ]
    if conflict:
        return (
            "disabled tokens have positive observed counts (a token cannot be "
            "both disabled to zero and appeared with a mandatory cell): "
            f"indices {conflict}"
        )
    appeared = [i for i, c in enumerate(counts) if c > 0 and i not in disabled_indices]
    k = len(appeared)
    if k > total:
        return (
            f"{k} appeared token(s) each require at least one frequency cell but "
            f"the fixed total is only {total}: non-zero tokens ({k}) exceed "
            f"budget ({total})"
        )
    enabled = [i for i in range(len(counts)) if i not in disabled_indices]
    if not enabled:
        return "every vocabulary token is disabled; no cell can hold the total"
    return None


def check_representable(
    merged_counts: Sequence[int],
    total: int,
    disabled_indices: frozenset[int] | set[int] = frozenset(),
) -> None:
    """Raise :class:`UnrepresentableError` if the allocation is impossible."""
    issue = representability_issue(merged_counts, total, disabled_indices)
    if issue is not None:
        raise UnrepresentableError(issue)


def is_representable(
    merged_counts: Sequence[int],
    total: int,
    disabled_indices: frozenset[int] | set[int] = frozenset(),
) -> bool:
    return representability_issue(merged_counts, total, disabled_indices) is None


def optimize_allocation(
    merged_counts: Sequence[int],
    vocab: Sequence[Symbol] | int,
    total: int,
    *,
    disabled: Iterable[Symbol] | Iterable[int] | None = None,
    disabled_indices: Iterable[int] | None = None,
) -> Allocation:
    """Compute the exact lexicographically-smallest optimal frequency vector.

    Parameters
    ----------
    merged_counts:
        Integer observed counts aligned with the fixed token order.
    vocab:
        The vocabulary sequence (used only for length / symbol reporting) or
        simply its size ``V``.
    total:
        Fixed budget ``N``.
    disabled / disabled_indices:
        Disabled symbols or their indices (forced zero).
    """
    counts = tuple(_as_int(c, "count") for c in merged_counts)
    for c in counts:
        if c < 0:
            raise SpecError("token counts must be non-negative integers")
    v_size = len(vocab) if not isinstance(vocab, int) else vocab
    if len(counts) != v_size:
        raise SpecError(
            f"merged_counts length {len(counts)} != vocabulary size {v_size}"
        )
    total_i = _as_int(total, "total")

    d_idx: set[int] = set(disabled_indices or ())
    if disabled is not None:
        if disabled_indices is not None:
            raise SpecError("pass either disabled or disabled_indices, not both")
        vocab_seq = tuple(vocab) if not isinstance(vocab, int) else None
        if vocab_seq is None:
            raise SpecError("disabled symbols require the vocabulary sequence")
        index = {s: i for i, s in enumerate(vocab_seq)}
        for s in disabled:
            if s not in index:
                raise SpecError(f"disabled symbol {s!r} is not in vocabulary")
            d_idx.add(index[s])
    for i in d_idx:
        if not (0 <= i < v_size):
            raise SpecError(f"disabled index {i} out of range [0, {v_size})")
    d_frozen = frozenset(d_idx)

    check_representable(counts, total_i, d_frozen)

    freq = [0] * v_size
    appeared = 0
    for i, c in enumerate(counts):
        if i in d_frozen:
            freq[i] = 0
        elif c > 0:
            # Every appeared token receives its mandatory first cell.
            freq[i] = 1
            appeared += 1
        # unseen enabled tokens stay at 0.

    remaining = total_i - appeared
    # One heap head per enabled token; each head is the marginal of the NEXT
    # unit for that token at its current frequency.
    heap: list[_MarginalHead] = [
        _MarginalHead(i, counts[i], freq[i])
        for i in range(v_size)
        if i not in d_frozen
    ]
    heapq.heapify(heap)

    for _ in range(remaining):
        head = heapq.heappop(heap)
        i = head.index
        freq[i] += 1
        heapq.heappush(heap, _MarginalHead(i, counts[i], freq[i]))

    frequencies = tuple(freq)
    if sum(frequencies) != total_i:  # defensive; cannot happen
        raise FreqCompilerError("internal allocation invariant violated")

    product = 1
    for f, c in zip(frequencies, counts):
        product *= pow(f, c)  # pow(0, 0) == 1 for unseen zero-frequency tokens

    return Allocation(
        frequencies=frequencies,
        merged_counts=counts,
        total=total_i,
        objective_product=product,
    )


def allocate_frequencies(
    merged_counts: Sequence[int],
    vocab: Sequence[Symbol] | int,
    total: int,
    *,
    disabled: Iterable[Symbol] | None = None,
    disabled_indices: Iterable[int] | None = None,
) -> tuple[int, ...]:
    """Convenience wrapper returning just the optimal frequency vector."""
    return optimize_allocation(
        merged_counts,
        vocab,
        total,
        disabled=disabled,
        disabled_indices=disabled_indices,
    ).frequencies


# ---------------------------------------------------------------------------
# Input normalization
# ---------------------------------------------------------------------------

def _normalize_vocab(vocab: Sequence[Symbol] | Mapping[Symbol, Any]) -> tuple[Symbol, ...]:
    if isinstance(vocab, Mapping):
        symbols = tuple(vocab.keys())
    elif isinstance(vocab, (str, bytes)):
        # A string is a character vocabulary (its characters define order).
        symbols = tuple(vocab) if isinstance(vocab, str) else tuple(vocab)
    else:
        try:
            symbols = tuple(vocab)
        except TypeError as exc:
            raise SpecError("vocab must be an ordered sequence of symbols") from exc
    if not symbols:
        raise SpecError("vocab must not be empty")
    seen: dict[Symbol, int] = {}
    for i, s in enumerate(symbols):
        try:
            hash(s)
        except TypeError as exc:
            raise SpecError(f"vocab symbol at index {i} is unhashable: {s!r}") from exc
        if s in seen:
            raise SpecError(
                f"duplicate vocab symbol {s!r} at indices {seen[s]} and {i}; "
                "token order must be fixed and unique"
            )
        seen[s] = i
    return symbols


def _normalize_disabled(
    disabled: Iterable[Symbol] | None,
    vocab: Sequence[Symbol],
    index: Mapping[Symbol, int],
) -> frozenset[int]:
    if disabled is None:
        return frozenset()
    try:
        items = tuple(disabled)
    except TypeError as exc:
        raise SpecError("disabled must be an iterable of vocabulary symbols") from exc
    idx: set[int] = set()
    for s in items:
        if s not in index:
            raise SpecError(f"disabled symbol {s!r} is not in the available vocabulary")
        idx.add(index[s])
    return frozenset(idx)


def _normalize_count_vector(
    raw: CountsLike,
    vocab: Sequence[Symbol],
    index: Mapping[Symbol, int],
    owner: ContextId,
) -> list[int]:
    """Normalize one context's counts to an aligned integer vector."""
    if isinstance(raw, Mapping):
        vec = [0] * len(vocab)
        for sym, value in raw.items():
            if sym not in index:
                raise SpecError(
                    f"context {owner!r}: count references unknown symbol {sym!r} "
                    "not present in the available vocabulary"
                )
            c = _as_int(value, f"count of {sym!r} in context {owner!r}")
            if c < 0:
                raise SpecError(f"context {owner!r}: counts must be non-negative")
            vec[index[sym]] = c
        return vec
    if isinstance(raw, (str, bytes)):
        raise SpecError(
            f"context {owner!r}: counts must be a symbol->int mapping or an "
            "integer sequence aligned with vocab, not a string"
        )
    try:
        seq = tuple(raw)
    except TypeError as exc:
        raise SpecError(
            f"context {owner!r}: counts must be a mapping or integer sequence"
        ) from exc
    if len(seq) != len(vocab):
        raise SpecError(
            f"context {owner!r}: count vector length {len(seq)} does not match "
            f"vocab size {len(vocab)}"
        )
    vec: list[int] = []
    for i, value in enumerate(seq):
        c = _as_int(value, f"count[{i}] of context {owner!r}")
        if c < 0:
            raise SpecError(f"context {owner!r}: counts must be non-negative")
        vec.append(c)
    return vec


def _is_int_like(value: Any) -> bool:
    try:
        operator_index(value)
        return True
    except TypeError:
        return False


def _normalize_contexts(
    contexts: Any,
    vocab: Sequence[Symbol],
    index: Mapping[Symbol, int],
) -> list[tuple[ContextId, list[int]]]:
    """Return ``[(context_id, aligned_counts), ...]`` in input order."""
    # Bare single count vector / mapping: wrap as one default context.
    if isinstance(contexts, Mapping):
        if all(_is_int_like(v) for v in contexts.values()):
            vec = _normalize_count_vector(contexts, vocab, index, "<default>")
            return [("<default>", vec)]
        result: list[tuple[ContextId, list[int]]] = []
        for cid, raw in contexts.items():
            if not _hashable(cid):
                raise SpecError("context ids must be hashable")
            result.append((cid, _normalize_count_vector(raw, vocab, index, cid)))
        return result
    if isinstance(contexts, (str, bytes)):
        raise SpecError("contexts must be a mapping of context id -> counts or a sequence")
    try:
        seq = tuple(contexts)
    except TypeError as exc:
        raise SpecError("contexts must be a mapping or a sequence of context counts") from exc
    # A bare aligned integer vector looks like a sequence of ints.
    if seq and all(_is_int_like(v) for v in seq):
        vec = _normalize_count_vector(seq, vocab, index, "<default>")
        return [("<default>", vec)]
    return [
        (cid, _normalize_count_vector(raw, vocab, index, cid))
        for cid, raw in enumerate(seq)
    ]


def _hashable(value: Any) -> bool:
    try:
        hash(value)
        return True
    except TypeError:
        return False


def _normalize_sharing(
    sharing: SharingSpec | None,
    context_ids: Sequence[ContextId],
) -> dict[ContextId, TableId]:
    """Return ``context_id -> table_id`` for contexts that share a table.

    Supports:
      * ``{context_id: table_id}`` (direct assignment),
      * ``{table_id: [context_id, ...]}`` (groups by table),
      * ``[[context_id, ...], ...]`` (explicit groups; table ids are indices).
    Contexts absent from the spec are standalone (their own row).
    """
    if sharing is None:
        return {}
    known = set(context_ids)
    assignment: dict[ContextId, TableId] = {}

    def assign(cid: ContextId, tid: TableId, where: str) -> None:
        if cid not in known:
            raise SpecError(f"sharing spec references unknown context id {cid!r} ({where})")
        if cid in assignment:
            raise SpecError(f"context {cid!r} is assigned to more than one shared table")
        assignment[cid] = tid

    if isinstance(sharing, Mapping):
        values = tuple(sharing.values())
        # {table_id: [context_ids]} when every value is a non-string sequence.
        if values and all(
            isinstance(v, Sequence) and not isinstance(v, (str, bytes)) for v in values
        ):
            for tid, members in sharing.items():
                members = tuple(members)
                if not members:
                    raise SpecError(f"sharing group for table {tid!r} is empty")
                for cid in members:
                    assign(cid, tid, f"table {tid!r}")
        else:
            for cid, tid in sharing.items():
                assign(cid, tid, "context->table mapping")
        return assignment

    if isinstance(sharing, (str, bytes)):
        raise SpecError("sharing must be a mapping or a sequence of context groups")
    try:
        groups = tuple(sharing)
    except TypeError as exc:
        raise SpecError("sharing must be a mapping or a sequence of context groups") from exc
    for gi, members in enumerate(groups):
        if isinstance(members, (str, bytes)) or not isinstance(members, Sequence):
            raise SpecError(
                f"sharing group {gi} must be a sequence of context ids, got {members!r}"
            )
        members = tuple(members)
        if not members:
            raise SpecError(f"sharing group {gi} is empty")
        for cid in members:
            assign(cid, gi, f"group {gi}")
    return assignment


# ---------------------------------------------------------------------------
# Main compiler entry points
# ---------------------------------------------------------------------------

def compile_row(
    counts: CountsLike,
    vocab: Sequence[Symbol],
    total: int,
    *,
    disabled: Iterable[Symbol] | None = None,
    table_id: TableId | None = None,
    context_ids: Sequence[ContextId] = (),
) -> FrequencyRow:
    """Compile a single row from one (possibly already merged) count vector."""
    symbols = _normalize_vocab(vocab)
    index = {s: i for i, s in enumerate(symbols)}
    d_idx = _normalize_disabled(disabled, symbols, index)
    vec = _normalize_count_vector(counts, symbols, index, context_ids[0] if context_ids else "<row>")
    allocation = optimize_allocation(vec, symbols, total, disabled_indices=d_idx)
    return FrequencyRow(
        symbols,
        allocation.frequencies,
        total,
        merged_counts=allocation.merged_counts,
        disabled=[symbols[i] for i in d_idx],
        table_id=table_id,
        context_ids=context_ids,
    )


def compile_frequency_tables(
    contexts: Any,
    vocab: Sequence[Symbol] | Mapping[Symbol, Any],
    total: int,
    *,
    disabled: Iterable[Symbol] | None = None,
    sharing: SharingSpec | None = None,
) -> CompiledFrequencyTables:
    """Compile all context rows, merging contexts that share a table.

    See the module docstring for the optimization and tie-break rules.

    Parameters
    ----------
    contexts:
        ``{context_id: counts}`` mapping, a sequence of per-context counts
        (ids ``0..n-1``), or a single bare count vector/mapping for one
        default context.  Each ``counts`` is ``{symbol: int}`` or an integer
        sequence aligned with ``vocab``.
    vocab:
        The available vocabulary in fixed token order (a sequence of unique
        hashable symbols; a mapping uses its key order).
    total:
        Fixed positive integer total frequency ``N`` for every row.
    disabled:
        Symbols forced to frequency zero in every row.
    sharing:
        Declares contexts that must merge into one shared table.  Accepted
        forms: ``{ctx_id: table_id}``, ``{table_id: [ctx_id, ...]}``, or
        ``[[ctx_id, ...], ...]``.  Omitted contexts get a private row.

    Returns
    -------
    CompiledFrequencyTables
        Rows in deterministic first-appearance order plus context lookup.

    Raises
    ------
    SpecError
        Invalid vocabulary/counts/sharing specification.
    UnrepresentableError
        A sharing unit has more appeared tokens than ``N`` (or an
        appeared-vs-disabled conflict); raised before any row is built.
    """
    symbols = _normalize_vocab(vocab)
    index = {s: i for i, s in enumerate(symbols)}
    total_i = _as_int(total, "total")
    if total_i <= 0:
        raise SpecError("total frequency must be a positive integer")
    d_idx = _normalize_disabled(disabled, symbols, index)

    normalized = _normalize_contexts(contexts, symbols, index)
    context_ids = [cid for cid, _ in normalized]
    sharing_assignment = _normalize_sharing(sharing, context_ids)

    # Group contexts into sharing units, preserving first-appearance order.
    units: list[dict[str, Any]] = []
    unit_by_key: dict[tuple[str, TableId], dict[str, Any]] = {}
    for cid, vec in normalized:
        if cid in sharing_assignment:
            key = ("shared", sharing_assignment[cid])
        else:
            key = ("private", cid)
        if key not in unit_by_key:
            unit = {
                "key": key,
                "table_id": key[1],
                "members": [],
                "merged": [0] * len(symbols),
            }
            unit_by_key[key] = unit
            units.append(unit)
        unit = unit_by_key[key]
        unit["members"].append(cid)
        for i, c in enumerate(vec):
            unit["merged"][i] += c

    # Pre-flight + optimization for EVERY unit before constructing any row,
    # so an unrepresentable budget is reported before the code table exists.
    plans: list[tuple[dict[str, Any], Allocation]] = []
    for unit in units:
        issue = representability_issue(unit["merged"], total_i, d_idx)
        if issue is not None:
            members = ", ".join(repr(m) for m in unit["members"])
            raise UnrepresentableError(
                f"cannot compile table for context(s) [{members}]: {issue}"
            )
        allocation = optimize_allocation(
            unit["merged"], symbols, total_i, disabled_indices=d_idx
        )
        plans.append((unit, allocation))

    rows: list[FrequencyRow] = []
    context_to_row: dict[ContextId, FrequencyRow] = {}
    disabled_symbols = frozenset(symbols[i] for i in d_idx)
    for unit, allocation in plans:
        row = FrequencyRow(
            symbols,
            allocation.frequencies,
            total_i,
            merged_counts=allocation.merged_counts,
            disabled=disabled_symbols,
            table_id=unit["table_id"],
            context_ids=tuple(unit["members"]),
        )
        rows.append(row)
        for cid in unit["members"]:
            context_to_row[cid] = row

    return CompiledFrequencyTables(symbols, total_i, rows, context_to_row)


# ---------------------------------------------------------------------------
# Functional row interfaces
# ---------------------------------------------------------------------------

def symbol_to_interval(row: FrequencyRow, symbol: Symbol) -> Interval:
    """Functional form of ``FrequencyRow.interval``."""
    return row.interval(symbol)


def interval_to_symbol(row: FrequencyRow, position: int) -> Symbol:
    """Functional form of ``FrequencyRow.symbol_at`` (reverse lookup)."""
    return row.symbol_at(position)


def compile_spec(spec: Mapping[str, Any]) -> CompiledFrequencyTables:
    """Compile from a JSON-friendly mapping with keys:

    ``contexts`` (or ``counts``), ``vocab``, ``total``, optional
    ``disabled`` and ``sharing`` (or ``groups``).
    """
    try:
        contexts = spec["contexts"]
    except KeyError:
        contexts = spec["counts"]
    return compile_frequency_tables(
        contexts,
        spec["vocab"],
        spec["total"],
        disabled=spec.get("disabled"),
        sharing=spec.get("sharing", spec.get("groups")),
    )
