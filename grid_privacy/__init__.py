"""grid_privacy: hierarchy-aware trajectory coarsening with k-participant
guarantees and per-trip distance error bounds.

Public API:

* :func:`solve_dict` — parse a JSON-compatible payload and return a result dict.
* :func:`solve_dataset` — solve a parsed :class:`Dataset`.
* :func:`build_dataset` / :class:`Dataset` / :class:`SolveConfig` /
  :class:`SolveResult` — lower-level building blocks.
* :class:`GridPrivacyError`, :class:`InputError`,
  :class:`ActiveCellLimitError` — error types.

Run the command line with ``python3 -m grid_privacy solve -i input.json``.
"""

from .core import (
    ActiveCellLimitError,
    Dataset,
    GridPrivacyError,
    HNode,
    Hierarchy,
    InputError,
    SolveConfig,
    SolveResult,
    Trip,
    build_dataset,
    load_payload,
    published_cell_distance,
    solve_dataset,
    solve_dict,
)

__version__ = "1.0.0"

__all__ = [
    "ActiveCellLimitError",
    "Dataset",
    "GridPrivacyError",
    "HNode",
    "Hierarchy",
    "InputError",
    "SolveConfig",
    "SolveResult",
    "Trip",
    "build_dataset",
    "load_payload",
    "published_cell_distance",
    "solve_dataset",
    "solve_dict",
    "__version__",
]
