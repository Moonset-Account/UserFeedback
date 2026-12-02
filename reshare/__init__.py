"""Resharing of a threshold share from a 3-member group to a 5-member group.

Public API (everything else in the package is an internal helper):

  reshare.params.PublicParameters      validated round parameters
  reshare.params.Commitment            coefficient-wise group commitment
  reshare.shares.SecretScalar          redacted private scalar
  reshare.shares.Share                 private (point, scalar) share
  reshare.shares.PublicShare           wire form (point, g^share)
  reshare.round.Dealer                 old member producing a contribution
  reshare.round.Receiver               new member collecting contributions
  reshare.round.Contribution           public per-dealer announcement
  reshare.round.SubShare               private dealer->receiver sub-share
  reshare.round.new_public_commitment  combine contributions into the new key
  reshare.round.verify_new_group_key   check N[0] == original public key
  reshare.round.check_reconstructed_public_key  threshold check of new shares
  reshare.demo                         deterministic small-field example
"""

from .errors import (
    CollectionIncomplete,
    ContributionError,
    DealerError,
    ExposureError,
    MessageFormatError,
    ParameterError,
    PointError,
    ReconstructionError,
    ReshareError,
    ShareIntegrityError,
)
from .params import Commitment, PublicParameters
from .round import (
    Contribution,
    Dealer,
    Receiver,
    SubShare,
    check_reconstructed_public_key,
    new_public_commitment,
    verify_new_group_key,
)
from .shares import (
    PublicShare,
    SecretScalar,
    Share,
    VerifiedSubShare,
    assert_no_full_key_exposure,
    reconstruct_secret,
)

__all__ = [
    "CollectionIncomplete",
    "Commitment",
    "Contribution",
    "ContributionError",
    "Dealer",
    "DealerError",
    "ExposureError",
    "MessageFormatError",
    "ParameterError",
    "PointError",
    "PublicParameters",
    "PublicShare",
    "Receiver",
    "ReconstructionError",
    "ReshareError",
    "SecretScalar",
    "Share",
    "ShareIntegrityError",
    "SubShare",
    "VerifiedSubShare",
    "assert_no_full_key_exposure",
    "check_reconstructed_public_key",
    "new_public_commitment",
    "reconstruct_secret",
    "verify_new_group_key",
]
