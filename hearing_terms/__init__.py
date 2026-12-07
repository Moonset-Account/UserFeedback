"""Hearing-panel term-list public-draft generation library.

Public API:
    Group, DraftResult -- data models
    generate -- select the best public draft
    supports, all_alignments -- legal-alignment checks for one group
    legal_drafts -- enumerate a group's distinct legal drafts
    word_weight_scorer -- scorer factory for a global term-weight table
    HearingTermsError, InvalidGroupError, InvalidInputError -- exceptions
"""

from .errors import (
    HearingTermsError,
    InvalidGroupError,
    InvalidInputError,
)
from .generator import (
    all_alignments,
    generate,
    legal_drafts,
    supports,
    word_weight_scorer,
)
from .model import DraftResult, Group

__all__ = [
    "Group",
    "DraftResult",
    "generate",
    "supports",
    "all_alignments",
    "legal_drafts",
    "word_weight_scorer",
    "HearingTermsError",
    "InvalidGroupError",
    "InvalidInputError",
]
