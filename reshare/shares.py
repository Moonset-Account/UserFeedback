"""Private share types and threshold reconstruction.

Private scalars live behind :class:`SecretScalar`, whose ``repr``/``str``/
``format`` never print the value.  Extracting the scalar is a deliberate,
named operation (``reveal()``) and public messages are built from a separate
``PublicShare`` value that only carries a point and a group element.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .errors import (
    ExposureError,
    PointError,
    ReconstructionError,
    ShareIntegrityError,
)
from .params import PublicParameters, is_in_subgroup, lagrange_at_zero, require_int


class SecretScalar:
    """An immutable private scalar that refuses to render its value.

    ``reveal()`` is the only way to obtain the integer.  ``repr``, ``str`` and
    ``format`` always return a redacted placeholder, so debug logging, trace
    output and error messages cannot accidentally carry a private key.
    """

    __slots__ = ("_value", "_modulus")

    def __init__(self, value: int, *, modulus: int) -> None:
        modulus = require_int(modulus, "modulus")
        require_int(value, "SecretScalar value")
        if modulus <= 1:
            raise ValueError("modulus must exceed 1")
        object.__setattr__(self, "_value", int(value) % modulus)
        object.__setattr__(self, "_modulus", modulus)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("SecretScalar is immutable")

    def reveal(self) -> int:
        """Return the raw integer.  Callers must not put it on the wire."""
        return self._value

    @property
    def modulus(self) -> int:
        return self._modulus

    def __repr__(self) -> str:
        return "SecretScalar(<redacted>)"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return repr(self)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SecretScalar):
            return NotImplemented
        return self._value == other._value and self._modulus == other._modulus

    def __hash__(self) -> int:
        return hash((self._value, self._modulus, "SecretScalar"))

    def __bool__(self) -> bool:
        return bool(self._value)


@dataclass(frozen=True)
class Share:
    """A private share (point, scalar) at one member coordinate."""

    point: int
    value: SecretScalar

    def __post_init__(self) -> None:
        require_int(self.point, "share point", PointError)
        if not isinstance(self.value, SecretScalar):
            raise PointError("share value must be a SecretScalar")

    def __repr__(self) -> str:
        # The point is public; the scalar is not.
        return f"Share(point={self.point}, value=<redacted>)"

    __str__ = __repr__


@dataclass(frozen=True)
class PublicShare:
    """The wire form of a share: coordinate plus ``g^{share}``.

    This is all that ever crosses the module boundary.  It is what a new
    member receives as a sub-share, and what is passed to the verifier.
    """

    point: int
    public_value: int

    def __post_init__(self) -> None:
        require_int(self.point, "public share point", PointError)
        require_int(self.public_value, "public share value", PointError)
        if self.point <= 0:
            raise PointError("public share point must be positive")

    def __repr__(self) -> str:
        return f"PublicShare(point={self.point}, public_value={self.public_value})"


def make_share(value: int, point: int, params: PublicParameters) -> Share:
    return Share(point=point, value=SecretScalar(value, modulus=params.q))


def public_of(share: Share, params: PublicParameters) -> PublicShare:
    """Map a private share to ``(point, g^{share})`` for the wire."""
    return PublicShare(
        point=share.point,
        public_value=pow(params.g, share.value.reveal(), params.p),
    )


@dataclass(frozen=True)
class VerifiedSubShare:
    """A sub-share that passed its dealer's commitment check.

    Holds the public form only, so a receiving member cannot read another
    member's scalar out of it; the scalar equivalent is reconstructed from the
    commitment inside :func:`new_share_from_contributions`.
    """

    dealer_point: int
    receiver_point: int
    public_value: int

    def __post_init__(self) -> None:
        require_int(self.dealer_point, "dealer point", PointError)
        require_int(self.receiver_point, "receiver point", PointError)
        require_int(self.public_value, "verified sub-share value", PointError)


def interpolate_share(
    params: PublicParameters,
    point: int,
    peers: Sequence[Share],
) -> SecretScalar:
    """Evaluate the shared polynomial at *point* from ``peers``' shares."""
    q = params.q
    if not peers:
        raise ReconstructionError("cannot interpolate from zero shares")
    seen: dict[int, SecretScalar] = {}
    for peer in peers:
        if not isinstance(peer, Share):
            raise ReconstructionError("peers must be Share instances")
        if peer.point in seen:
            raise ReconstructionError(f"duplicate share point {peer.point}")
        seen[peer.point] = peer.value
    if point not in seen:
        raise ReconstructionError(f"missing share for point {point}")
    points = tuple(seen)
    acc = 0
    for peer_point, peer_value in seen.items():
        coeff = lagrange_at_zero(points, peer_point, q)
        acc = (acc + coeff * peer_value.reveal()) % q
    return SecretScalar(acc, modulus=q)


def reconstruct_secret(params: PublicParameters, shares: Sequence[Share]) -> SecretScalar:
    """Interpolate the shared secret at zero from a threshold of shares."""
    q = params.q
    if len(shares) < params.new_threshold:
        raise ReconstructionError(
            "fewer shares than the new threshold; refusing to interpolate"
        )
    seen_points: dict[int, SecretScalar] = {}
    for share in shares:
        if not isinstance(share, Share):
            raise ReconstructionError("shares must be Share instances")
        if share.point in seen_points:
            raise ReconstructionError(f"duplicate share point {share.point}")
        seen_points[share.point] = share.value
    points = tuple(seen_points)
    acc = 0
    for point, value in seen_points.items():
        coeff = lagrange_at_zero(points, point, q)
        acc = (acc + coeff * value.reveal()) % q
    return SecretScalar(acc, modulus=q)


def verify_share_against_commitment(
    params: PublicParameters,
    share: Share,
    commitment,
    *,
    error=ShareIntegrityError,
) -> None:
    """Check ``g^{share.value}`` equals the commitment evaluated at its point.

    ``commitment`` is a :class:`reshare.params.Commitment`.
    """
    from .params import Commitment  # local import keeps cycles out

    if not isinstance(share, Share):
        raise error("share must be a Share")
    if not isinstance(commitment, Commitment):
        raise error("commitment must be a Commitment")
    left = pow(params.g, share.value.reveal(), params.p)
    right = commitment.evaluate(params, share.point)
    if left != right:
        raise error(f"share at point {share.point} does not match commitment")


def verify_public_value(
    params: PublicParameters,
    point: int,
    public_value: int,
    commitment,
    *,
    error=ShareIntegrityError,
) -> None:
    """Check ``public_value`` equals the commitment evaluated at *point*."""
    from .params import Commitment  # local import keeps cycles out

    if not isinstance(commitment, Commitment):
        raise error("commitment must be a Commitment")
    require_int(point, "point", error)
    require_int(public_value, "public_value", error)
    if not is_in_subgroup(params, public_value):
        raise error("public value is not in the order-q subgroup")
    if public_value != commitment.evaluate(params, point):
        raise error(f"public value at point {point} does not match commitment")


def assert_no_full_key_exposure(payload: object) -> None:
    """Refuse any outward payload that carries a complete private key.

    The check is structural: payloads must be composed of :class:`PublicShare`,
    :class:`VerifiedSubShare`, ints, strings and containers.  A bare
    :class:`SecretScalar` or :class:`Share` anywhere in the structure means the
    caller is about to emit a full key or a full share, which this module never
    does.
    """
    stack = [payload]
    while stack:
        item = stack.pop()
        if isinstance(item, (SecretScalar, Share)):
            raise ExposureError(
                "refusing to emit a payload containing a full private key/share"
            )
        if isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            stack.extend(item)
