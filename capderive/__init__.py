"""Capability derivation for a restricted runtime with bounded pointer encodings.

Public API (re-exported from :mod:`capderive.encoding`):

* :class:`Capability`          -- a parent/derived capability (half-open interval + rights)
* :class:`DerivedCapability`   -- a successful derivation plus the encoding that produced it
* :class:`Encoding`            -- one concrete (exponent, base mantissa, end mantissa) code
* :class:`DerivationResult`    -- full report returned by :func:`derive_capability`
* :class:`DerivationFailure`   -- exception carrying the diagnostic for the no-solution case
* :func:`derive_capability`    -- main entry point
* :func:`derive_or_raise`      -- convenience wrapper that raises on no solution
* :func:`reconstruct`          -- rebuild (base, end) for one encoding at one cursor
* :func:`nearest_congruent`    -- the nearest same-residue-address rule (ties -> small address)
"""

from .encoding import (
    CHILD_NOT_COVERED,
    FORBIDDEN_OVERLAP,
    PARENT_OVERFLOW_HIGH,
    PARENT_OVERFLOW_LOW,
    Capability,
    CandidateReport,
    DerivationFailure,
    DerivationResult,
    DerivedCapability,
    Encoding,
    FailureRun,
    derive_capability,
    derive_or_raise,
    nearest_congruent,
    reconstruct,
)

__all__ = [
    "CHILD_NOT_COVERED",
    "FORBIDDEN_OVERLAP",
    "PARENT_OVERFLOW_HIGH",
    "PARENT_OVERFLOW_LOW",
    "Capability",
    "CandidateReport",
    "DerivationFailure",
    "DerivationResult",
    "DerivedCapability",
    "Encoding",
    "FailureRun",
    "derive_capability",
    "derive_or_raise",
    "nearest_congruent",
    "reconstruct",
]
