"""Serial link receiver model.

Public API
----------
:data:`LOW`, :data:`HIGH`, :data:`MISSING`
    Observation cell states.
:class:`Candidate`
    One (bit width, per-bit drift) rational parameter set.
:class:`RxConfig`
    Receiver configuration (candidates, sample offsets, reset bound).
:class:`BitSample`, :class:`CandidateEvaluation`, :class:`FrameEntry`,
:class:`ResetEvent`, :class:`Diagnostic`, :class:`DecodeResult`
    Result records.
:func:`decode_observation`
    Decode a complete observation in one call.
:class:`SerialReceiver`
    Streaming receiver; segmented feeding yields the same frames as a
    one-shot read.
:func:`naive_independent_fill_decode`
    Reference helper used by the tests to demonstrate the
    "fill each missing cell per bit independently" fallacy.
"""

from .model import (
    LOW,
    HIGH,
    MISSING,
    Candidate,
    RxConfig,
    BitSample,
    CandidateEvaluation,
    FrameEntry,
    ResetEvent,
    Diagnostic,
    DecodeResult,
    decode_observation,
    SerialReceiver,
    stable_horizon,
    naive_independent_fill_decode,
)

__all__ = [
    "LOW",
    "HIGH",
    "MISSING",
    "Candidate",
    "RxConfig",
    "BitSample",
    "CandidateEvaluation",
    "FrameEntry",
    "ResetEvent",
    "Diagnostic",
    "DecodeResult",
    "decode_observation",
    "SerialReceiver",
    "stable_horizon",
    "naive_independent_fill_decode",
]
