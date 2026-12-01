"""Offline admission library for range-bounded tenant usage commitments."""

from admission.errors import AdmissionError, VerificationFailure
from admission.group import DEFAULT_GROUP, Group
from admission.prover import prove_usage
from admission.report import AdmissionReport, BatchResult, BitProof, Receipt, SideProof
from admission.synthetic import SeedStream, make_synthetic_report
from admission.verifier import (
    STAGE_BIT_PROOFS,
    STAGE_DUPLICATE,
    STAGE_GROUP_ELEMENTS,
    STAGE_PARAMETERS,
    STAGE_RECOMBINATION,
    STAGE_STRUCTURE,
    VerificationResult,
    admit_batch,
    verify_report,
)

__all__ = [
    "AdmissionError",
    "VerificationFailure",
    "Group",
    "DEFAULT_GROUP",
    "prove_usage",
    "AdmissionReport",
    "BitProof",
    "SideProof",
    "BatchResult",
    "Receipt",
    "SeedStream",
    "make_synthetic_report",
    "verify_report",
    "admit_batch",
    "VerificationResult",
    "STAGE_STRUCTURE",
    "STAGE_GROUP_ELEMENTS",
    "STAGE_PARAMETERS",
    "STAGE_BIT_PROOFS",
    "STAGE_RECOMBINATION",
    "STAGE_DUPLICATE",
]
