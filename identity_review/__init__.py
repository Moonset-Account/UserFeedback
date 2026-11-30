"""Identity review module.

Public API::

    from identity_review import (
        Record, ManualCorrection, Source,
        Rules, load_rules, review, build_candidates,
    )

See ``README.md`` for the full contract.
"""

from .engine import CandidateSet, build_candidates, review
from .model import (
    ManualCorrection,
    Observation,
    Provenance,
    Record,
    ReviewResult,
    Source,
    Status,
    Subject,
)
from .rules import (
    BIRTHDAY,
    CERTIFICATE_ID,
    NAME,
    Rules,
    birthday_candidates,
    load_rules,
    normalise_birthday,
    normalise_certificate,
    normalise_name,
)

__all__ = [
    "BIRTHDAY",
    "CERTIFICATE_ID",
    "NAME",
    "CandidateSet",
    "ManualCorrection",
    "Observation",
    "Provenance",
    "Record",
    "ReviewResult",
    "Rules",
    "Source",
    "Status",
    "Subject",
    "birthday_candidates",
    "build_candidates",
    "load_rules",
    "normalise_birthday",
    "normalise_certificate",
    "normalise_name",
    "review",
]
