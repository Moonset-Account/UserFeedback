"""preservation-deadline — decide when a preserved evidentiary item may move.

Given a forest of evidentiary items (originals and copies), a set of
institutional instructions ("directives") interpreted on each institution's own
working calendar and timezone, and the actual receipt times of those
instructions, compute for any observation moment:

* the earliest instant at which each item may defensibly be transferred, and
* every still-valid instruction that blocks that determination.

All answers are pure functions of the supplied facts, so a historical question
re-asked later yields the same answer (``Engine.assert_recomputable``).

See ``README.md`` for the model and worked examples.
"""

from __future__ import annotations

from .calendar import Calendar, default_calendar
from .engine import Engine, availability, cut_corpus
from .loader import load_corpus_document, load_corpus_file
from .errors import (
    DataError,
    EvaluationError,
    InputError,
    LineageError,
    NaiveTimestampError,
    OutOfRangeError,
    PreservationError,
    UnknownTimezoneError,
)
from .model import Corpus, Directive, Document, Institution
from .timeutil import canonical, instant_text, parse_instant, resolve_zone
from .verdict import (    Basis,
    Obstruction,
    ReleaseView,
    STATUS_CLEAR,
    STATUS_PRESERVED,
    STATUS_UNDETERMINED,
    STATUS_UNKNOWN,
    Verdict,
)

__version__ = "0.1.0"

__all__ = [
    "Engine",
    "Corpus",
    "Directive",
    "Document",
    "Institution",
    "Calendar",
    "default_calendar",
    "cut_corpus",
    "availability",
    "load_corpus_document",
    "load_corpus_file",
    "Verdict",
    "Basis",
    "Obstruction",
    "ReleaseView",
    "STATUS_CLEAR",
    "STATUS_PRESERVED",
    "STATUS_UNDETERMINED",
    "STATUS_UNKNOWN",
    "PreservationError",
    "InputError",
    "DataError",
    "LineageError",
    "EvaluationError",
    "OutOfRangeError",
    "UnknownTimezoneError",
    "NaiveTimestampError",
    "canonical",
    "instant_text",
    "parse_instant",
    "resolve_zone",
    "__version__",
]
