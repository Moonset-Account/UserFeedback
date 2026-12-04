"""freqcompiler — integer cumulative-frequency table compiler.

Public entry points::

    from freqcompiler import (
        compile_frequency_tables, compile_row, compile_spec,
        optimize_allocation, allocate_frequencies,
        check_representable, is_representable,
        FrequencyRow, CompiledFrequencyTables, Interval, Allocation,
        FreqCompilerError, SpecError, UnrepresentableError,
        symbol_to_interval, interval_to_symbol,
    )

The package is stdlib-only and targets Python 3.11.
"""

from .core import (
    Allocation,
    CompiledFrequencyTables,
    FreqCompilerError,
    FrequencyRow,
    Interval,
    SpecError,
    UnrepresentableError,
    allocate_frequencies,
    check_representable,
    compile_frequency_tables,
    compile_row,
    compile_spec,
    interval_to_symbol,
    is_representable,
    optimize_allocation,
    symbol_to_interval,
)

__version__ = "1.0.0"

__all__ = [
    "Allocation",
    "CompiledFrequencyTables",
    "FreqCompilerError",
    "FrequencyRow",
    "Interval",
    "SpecError",
    "UnrepresentableError",
    "allocate_frequencies",
    "check_representable",
    "compile_frequency_tables",
    "compile_row",
    "compile_spec",
    "interval_to_symbol",
    "is_representable",
    "optimize_allocation",
    "symbol_to_interval",
]
