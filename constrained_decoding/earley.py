"""Byte-level Earley recognition for Unicode-terminal grammars.

A :class:`~constrained_decoding.grammar.Grammar` is compiled into a CFG whose
terminal alphabet is the byte values ``0..255``: every Unicode terminal is
replaced by its UTF-8 byte chain.  Feeding the concatenation of vocabulary
fragments to this parser therefore handles uniformly:

* a token that contains bytes from several terminals and crosses
  nonterminal (grammar node) boundaries;
* a token that carries only the first one or two bytes of a multibyte
  character;
* arbitrary byte values, including bytes that are not valid UTF-8 alone.

The parser is a standard Earley chart parser with per-column prediction /
completion closure.  It is run from scratch on each distinct byte prefix and
results are memoized by the engine, so different tokenizations of the same
bytes share one analysis.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from .grammar import Grammar, Nonterminal, Terminal

# An Earley item is (production_index, dot_position, origin_column).
Item = tuple[int, int, int]
# A compiled RHS symbol is either a byte terminal (int 0..255) or a
# nonterminal name (str).
ByteSymbol = int | str
ByteProduction = tuple[str, tuple[ByteSymbol, ...]]


@dataclass(frozen=True)
class ByteGrammar:
    """The byte-level compilation of a :class:`Grammar`."""

    start: str
    productions: tuple[ByteProduction, ...]
    byte_terminals: frozenset[int]


def compile_byte_grammar(grammar: Grammar) -> ByteGrammar:
    """Expand every Unicode terminal into its UTF-8 byte chain."""
    compiled: list[ByteProduction] = []
    byte_terminals: set[int] = set()
    for prod in grammar.productions:
        rhs: list[ByteSymbol] = []
        for sym in prod.rhs:
            if isinstance(sym, Terminal):
                for byte in sym.utf8:
                    rhs.append(int(byte))
                    byte_terminals.add(int(byte))
            elif isinstance(sym, Nonterminal):
                rhs.append(sym.name)
            else:  # pragma: no cover - Grammar validates symbols
                raise TypeError(f"unsupported symbol {sym!r}")
        compiled.append((prod.lhs, tuple(rhs)))
    return ByteGrammar(
        start=grammar.start,
        productions=tuple(compiled),
        byte_terminals=frozenset(byte_terminals),
    )


@dataclass(frozen=True)
class Analysis:
    """Parse result for one byte prefix."""

    data: bytes
    charts: tuple[frozenset[Item], ...]
    accepts: bool
    viable: bool
    nbytes: int


class ByteEarley:
    """Earley recognizer over byte strings.

    The column loop is factored into :meth:`process_column` so callers (the
    completion oracle) can extend a chart already built for a byte prefix
    instead of re-parsing the whole prefix from scratch.
    """

    def __init__(self, byte_grammar: ByteGrammar):
        self.bg = byte_grammar
        self.productions = byte_grammar.productions
        self.start_indices: tuple[int, ...] = tuple(
            i for i, (lhs, _rhs) in enumerate(self.productions) if lhs == byte_grammar.start
        )
        if not self.start_indices:
            # Grammar validation normally prevents this.
            raise ValueError(f"start symbol {byte_grammar.start!r} has no production")
        self._by_lhs: dict[str, list[int]] = {}
        for i, (lhs, _rhs) in enumerate(self.productions):
            self._by_lhs.setdefault(lhs, []).append(i)

    def fresh_charts(self, nbytes: int) -> list[set[Item]]:
        """Create the empty chart columns for a byte string of ``nbytes``."""
        return [set() for _ in range(nbytes + 1)]

    def seed_start(self, charts: list[set[Item]]) -> None:
        """Seed the start productions in column 0."""
        for pi in self.start_indices:
            charts[0].add((pi, 0, 0))

    def process_column(self, charts: list[set[Item]], i: int, data: bytes) -> None:
        """Run prediction / scan / completion closure for column ``i``.

        Scans read ``data[i]`` into column ``i+1`` when ``i < len(data)``;
        prediction and completion only add items to the current column.  The
        method is idempotent w.r.t. already-present items, which makes
        re-processing a boundary column during incremental extension safe.
        """
        chart = charts[i]
        queue: deque[Item] = deque(chart)
        while queue:
            item = queue.popleft()
            pi, dot, origin = item
            _lhs, rhs = self.productions[pi]

            if dot == len(rhs):
                # Completion: advance every parent item waiting for lhs.
                # Snapshot charts[origin] because origin == i is possible
                # for epsilon productions and we mutate the current chart.
                for parent in list(charts[origin]):
                    ppi, pdot, porigin = parent
                    _plhs, prhs = self.productions[ppi]
                    if pdot < len(prhs) and prhs[pdot] == _lhs:
                        advanced = (ppi, pdot + 1, porigin)
                        if advanced not in chart:
                            chart.add(advanced)
                            queue.append(advanced)
                continue

            symbol = rhs[dot]
            if isinstance(symbol, int):
                # Byte terminal scan.
                if i < len(data) and data[i] == symbol:
                    scanned = (pi, dot + 1, origin)
                    target = charts[i + 1]
                    if scanned not in target:
                        target.add(scanned)
            else:
                # Nonterminal prediction.
                for ppi in self._by_lhs.get(symbol, ()):  # type: ignore[arg-type]
                    predicted = (ppi, 0, i)
                    if predicted not in chart:
                        chart.add(predicted)
                        queue.append(predicted)

    def summarize(self, data: bytes, charts: list[set[Item]]) -> Analysis:
        n = len(data)
        accepts = any(
            (pi, len(self.productions[pi][1]), 0) in charts[n] for pi in self.start_indices
        )
        # The final column is the frontier after consuming all bytes.  Any
        # item with RHS symbols left means the prefix can syntactically be
        # extended (possibly through a non-productive cycle, which the
        # vocabulary search handles by budget exhaustion).
        viable = accepts or any(
            dot < len(self.productions[pi][1]) for (pi, dot, _origin) in charts[n]
        )
        return Analysis(
            data=bytes(data),
            charts=tuple(frozenset(c) for c in charts),
            accepts=accepts,
            viable=viable,
            nbytes=n,
        )

    def analyze(self, data: bytes) -> Analysis:
        """Run Earley on ``data`` from scratch and return the analysis."""
        charts = self.fresh_charts(len(data))
        self.seed_start(charts)
        for i in range(len(data) + 1):
            self.process_column(charts, i, data)
        return self.summarize(data, charts)

    def accepts(self, data: bytes) -> bool:
        return self.analyze(data).accepts

    def viable(self, data: bytes) -> bool:
        return self.analyze(data).viable
