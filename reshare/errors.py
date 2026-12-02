"""Exception types for the resharing module."""


class ReshareError(Exception):
    """Base class for all errors raised by :mod:`reshare`."""


class ParameterError(ReshareError, ValueError):
    """The public group/round parameters are malformed or inconsistent."""


class PointError(ReshareError, ValueError):
    """A participant coordinate is zero, duplicated, or out of range."""


class DealerError(ReshareError, ValueError):
    """A dealer refused to contribute (not selected, bad share, bad profile)."""


class ContributionError(ReshareError, ValueError):
    """A contribution is malformed, forged, or not valid for this round."""


class CollectionIncomplete(ReshareError):
    """Not every selected dealer supplied all pieces for this round.

    The message carries no secret material.  Callers must keep the previous
    share: no partial subset may be combined.
    """


class ShareIntegrityError(ReshareError):
    """The public polynomial commitment does not match the commitments."""


class ReconstructionError(ReshareError):
    """Shares could not reconstruct, or the result failed verification."""


class ExposureError(ReshareError):
    """An operation would have leaked a full private key or scalar."""


class MessageFormatError(ReshareError):
    """An external message is not in the documented wire format."""
