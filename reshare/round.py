"""The resharing round: dealers, receivers, contributions and output checks.

Protocol (all arithmetic in ``F_q`` unless stated otherwise):

* The old group holds a degree ``old_threshold - 1`` polynomial ``f`` with
  ``f(0) = s`` and public commitment ``E = (g^{a_0}, ..., g^{a_{d_old}})``.
* An old member ``i`` in the selected dealer set ``S`` computes its Lagrange
  coefficient about zero ``lambda_i`` over ``S`` and uses
  ``f(x_i) * lambda_i`` as the constant term of a fresh random polynomial
  ``h_i`` of degree ``new_threshold - 1``.
* Dealer ``i`` publishes the coefficient-wise commitment
  ``C_i = (g^{h_i,0}, ..., g^{h_i,d_new})`` and hands ``h_i(x_j)`` privately to
  new member ``j``.  The receiver checks ``g^{h_i(x_j)}`` against ``C_i`` and
  checks ``C_i[0]`` against the old public commitment::

      C_i[0] == E(x_i)^{lambda_i}

* New member ``j`` accepts one valid sub-share from **every** selected dealer
  of the same round and same selected set, then forms
  ``share_j = sum_i h_i(x_j)``.  If any piece is missing it keeps the share
  it held from the previous round.
* Because ``sum_i lambda_i * f(x_i) = f(0) = s``, the new group's polynomial
  ``H = sum_i h_i`` has ``H(0) = s``; its public commitment is
  ``N = prod_i C_i`` (the Lagrange weight is already inside each constant
  term) and ``N[0] == g^s``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from .errors import (
    CollectionIncomplete,
    ContributionError,
    DealerError,
    MessageFormatError,
    ParameterError,
    PointError,
    ShareIntegrityError,
)
from .params import (
    Commitment,
    PublicParameters,
    combine_commitments,
    is_in_subgroup,
    require_int,
    validate_commitment,
)
from .shares import (
    SecretScalar,
    Share,
    VerifiedSubShare,
    assert_no_full_key_exposure,
    verify_public_value,
)


def _require_round_id(round_id: object) -> str:
    if not isinstance(round_id, str) or not round_id:
        raise ParameterError("round_id must be a non-empty string")
    return round_id


def _normalise_receivers(
    receivers: Iterable[int],
    params: PublicParameters,
) -> tuple[int, ...]:
    try:
        result = tuple(receivers)
    except TypeError as exc:  # pragma: no cover - defensive
        raise PointError("receivers must be an iterable of ints") from exc
    seen: dict[int, None] = {}
    for point in result:
        require_int(point, "receiver point", PointError)
        if point not in params.new_points:
            raise PointError(f"receiver point {point} is not a new member")
        if point in seen:
            raise PointError(f"receiver point {point} is duplicated")
        seen[point] = None
    if not result:
        raise PointError("a contribution must target at least one receiver")
    return result


@dataclass(frozen=True)
class SubShare:
    """A private sub-share ``h_i(x_j)`` handed to one receiver.

    This travels on the private channel between dealer and receiver.  It is a
    single sub-share, not a complete key, and its ``repr`` never prints the
    scalar.
    """

    receiver_point: int
    value: SecretScalar

    def __post_init__(self) -> None:
        require_int(self.receiver_point, "receiver point", PointError)
        if not isinstance(self.value, SecretScalar):
            raise PointError("sub-share value must be a SecretScalar")

    def __repr__(self) -> str:
        return f"SubShare(receiver_point={self.receiver_point}, value=<redacted>)"

    __str__ = __repr__


@dataclass(frozen=True)
class Contribution:
    """A dealer's public announcement for one round.

    It carries no scalar, only the group commitment and identifiers.  It is
    safe to serialise (`to_dict`/`from_dict`), and the dealer's private
    sub-shares are delivered separately.
    """

    round_id: str
    dealer_point: int
    selected_points: tuple[int, ...]
    commitment: Commitment
    receivers: tuple[int, ...]

    def __post_init__(self) -> None:
        _require_round_id(self.round_id)
        require_int(self.dealer_point, "dealer_point", PointError)
        try:
            selected = tuple(self.selected_points)
            receivers = tuple(self.receivers)
        except TypeError as exc:  # pragma: no cover - defensive
            raise ParameterError(
                "selected_points and receivers must be sequences"
            ) from exc
        if not selected:
            raise ParameterError("selected_points must not be empty")
        if len(set(selected)) != len(selected):
            raise ParameterError("selected_points contains duplicates")
        if not receivers:
            raise ParameterError("receivers must not be empty")
        if len(set(receivers)) != len(receivers):
            raise ParameterError("receivers contains duplicates")
        object.__setattr__(self, "selected_points", selected)
        object.__setattr__(self, "receivers", receivers)

    def to_dict(self) -> dict:
        """JSON-safe public message; contains no secret scalar."""
        payload = {
            "round_id": self.round_id,
            "dealer_point": self.dealer_point,
            "selected_points": list(self.selected_points),
            "commitment": list(self.commitment.elements),
            "receivers": list(self.receivers),
        }
        assert_no_full_key_exposure(payload)
        return payload

    @classmethod
    def from_dict(cls, data: Mapping) -> "Contribution":
        if not isinstance(data, Mapping):
            raise MessageFormatError("contribution must be a mapping")
        try:
            commitment = Commitment(tuple(data["commitment"]))
            return cls(
                round_id=data["round_id"],
                dealer_point=data["dealer_point"],
                selected_points=tuple(data["selected_points"]),
                commitment=commitment,
                receivers=tuple(data["receivers"]),
            )
        except MessageFormatError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise MessageFormatError(f"malformed contribution: {exc}") from exc


class Dealer:
    """One selected old member acting as a dealer in a single round."""

    def __init__(
        self,
        params: PublicParameters,
        round_id: str,
        dealer_point: int,
        old_share: Share,
        old_commitment: Commitment,
        old_public_key: int,
    ) -> None:
        self._params = params
        self._round_id = _require_round_id(round_id)
        require_int(dealer_point, "dealer_point", PointError)
        if dealer_point not in params.selected_old_points:
            raise DealerError(
                f"point {dealer_point} is not a selected dealer this round"
            )
        if not isinstance(old_share, Share) or old_share.point != dealer_point:
            raise DealerError("old_share must belong to this dealer's point")
        validate_commitment(
            params,
            old_commitment,
            expected_length=params.old_threshold,
            name="old_commitment",
            error=DealerError,
        )
        require_int(old_public_key, "old_public_key", DealerError)
        if not is_in_subgroup(params, old_public_key):
            raise DealerError("old_public_key is not in the order-q subgroup")
        if old_public_key != old_commitment.constant:
            raise DealerError("old_public_key does not equal E[0]")
        # A dealer must hold a genuine share of the old committed polynomial.
        if pow(params.g, old_share.value.reveal(), params.p) != old_commitment.evaluate(
            params, dealer_point
        ):
            raise DealerError(
                "old_share does not match the old public commitment"
            )
        self._share = old_share
        self._old_commitment = old_commitment

    @property
    def point(self) -> int:
        return self._share.point

    def lagrange_coefficient(self) -> int:
        return self._params.lagrange_coefficient(self.point)

    def contribute(
        self,
        rng,
        receivers: Sequence[int] | None = None,
    ) -> tuple[Contribution, dict[int, SubShare]]:
        """Produce the public announcement and the private sub-shares.

        ``rng`` must expose ``randrange(q)`` (e.g. ``random.Random(seed)``).
        The constant term is deterministic for this round; the higher
        coefficients are fresh randomness supplied by ``rng``.
        """
        params = self._params
        q = params.q
        receivers = _normalise_receivers(
            params.new_points if receivers is None else receivers, params
        )
        if not hasattr(rng, "randrange"):
            raise DealerError("rng must provide randrange(q)")
        lagrange = self.lagrange_coefficient()
        constant = self._share.value.reveal() * lagrange % q
        coefficients = [constant]
        for _ in range(params.new_threshold - 1):
            coefficients.append(rng.randrange(q))

        commitment = Commitment(
            tuple(pow(params.g, coefficient, params.p) for coefficient in coefficients)
        )
        # The constant commitment must match the old group's public view.
        expected_constant = pow(
            self._old_commitment.evaluate(params, self.point), lagrange, params.p
        )
        if commitment.constant != expected_constant:
            raise ShareIntegrityError(
                "dealer's constant commitment does not match the old commitment"
            )

        deliveries: dict[int, SubShare] = {}
        for receiver in receivers:
            value = evaluate_polynomial(coefficients, receiver, q)
            deliveries[receiver] = SubShare(
                receiver_point=receiver,
                value=SecretScalar(value, modulus=q),
            )

        contribution = Contribution(
            round_id=self._round_id,
            dealer_point=self.point,
            selected_points=params.selected_old_points,
            commitment=commitment,
            receivers=receivers,
        )
        return contribution, deliveries


def evaluate_polynomial(coefficients: Sequence[int], point: int, q: int) -> int:
    """Horner evaluation in ``F_q``."""
    acc = 0
    for coefficient in reversed(coefficients):
        acc = (acc * point + coefficient) % q
    return acc


class Receiver:
    """One new member collecting contributions for a single round.

    ``previous_share`` is the share this member held before the round.  Unless
    every selected dealer supplies a valid sub-share for the same round and the
    same selected set, :meth:`advance` returns that previous share unchanged.
    """

    def __init__(
        self,
        params: PublicParameters,
        round_id: str,
        new_point: int,
        old_commitment: Commitment,
        previous_share: Share | None = None,
    ) -> None:
        self._params = params
        self._round_id = _require_round_id(round_id)
        require_int(new_point, "new_point", PointError)
        if new_point not in params.new_points:
            raise PointError(f"point {new_point} is not a new member")
        validate_commitment(
            params,
            old_commitment,
            expected_length=params.old_threshold,
            name="old_commitment",
        )
        if previous_share is not None:
            if not isinstance(previous_share, Share):
                raise PointError("previous_share must be a Share")
        else:
            previous_share = None
        self._point = new_point
        self._old_commitment = old_commitment
        self._previous = previous_share
        self._accepted: dict[int, SecretScalar] = {}
        self._commitments: dict[int, Commitment] = {}

    @property
    def point(self) -> int:
        return self._point

    @property
    def previous_share(self) -> Share | None:
        return self._previous

    @property
    def accepted_dealers(self) -> tuple[int, ...]:
        return tuple(sorted(self._accepted))

    def accept(self, contribution: Contribution, sub_share: SubShare) -> VerifiedSubShare:
        """Verify a dealer's pair and record it; raises on anything invalid."""
        params = self._params
        if not isinstance(contribution, Contribution):
            raise ContributionError("contribution must be a Contribution")
        if not isinstance(sub_share, SubShare):
            raise ContributionError("sub_share must be a SubShare")

        if contribution.round_id != self._round_id:
            raise ContributionError(
                "contribution belongs to a different round than this receiver"
            )
        if contribution.selected_points != params.selected_old_points:
            raise ContributionError(
                "contribution was produced for a different selected dealer set"
            )
        if contribution.dealer_point not in params.selected_old_points:
            raise ContributionError(
                f"dealer {contribution.dealer_point} is not selected this round"
            )
        if self._point not in contribution.receivers:
            raise ContributionError(
                f"contribution does not target receiver {self._point}"
            )
        if sub_share.receiver_point != self._point:
            raise ContributionError("sub-share is addressed to another receiver")
        if contribution.dealer_point in self._accepted:
            raise ContributionError(
                f"duplicate contribution from dealer {contribution.dealer_point}"
            )

        validate_commitment(
            params,
            contribution.commitment,
            expected_length=params.new_threshold,
            name="commitment",
            error=ContributionError,
        )

        # Constant commitment against the original group's public view.
        lagrange = params.lagrange_coefficient(contribution.dealer_point)
        expected_constant = pow(
            self._old_commitment.evaluate(params, contribution.dealer_point),
            lagrange,
            params.p,
        )
        if contribution.commitment.constant != expected_constant:
            raise ContributionError(
                "constant commitment does not match the old public commitment"
            )

        public_value = pow(params.g, sub_share.value.reveal(), params.p)
        verify_public_value(
            params,
            self._point,
            public_value,
            contribution.commitment,
            error=ContributionError,
        )

        self._accepted[contribution.dealer_point] = sub_share.value
        self._commitments[contribution.dealer_point] = contribution.commitment
        return VerifiedSubShare(
            dealer_point=contribution.dealer_point,
            receiver_point=self._point,
            public_value=public_value,
        )

    def is_complete(self) -> bool:
        return set(self._accepted) == set(self._params.selected_old_points)

    def new_public_commitment(self) -> Commitment:
        """``N = prod_i C_i`` over the accepted dealers.

        The Lagrange weights are already baked into each dealer's constant
        term, so the new commitment is the plain element-wise product; its
        constant is ``g^{sum_i lambda_i f(x_i)} = g^s``.
        """
        if not self._accepted:
            raise CollectionIncomplete("no contributions accepted yet")
        dealers = sorted(self._accepted)
        commitments = tuple(self._commitments[dealer] for dealer in dealers)
        coefficients = tuple(1 for _ in dealers)
        return combine_commitments(self._params, commitments, coefficients)

    def finalize(self) -> Share:
        """Combine all accepted sub-shares into this member's new share."""
        missing = set(self._params.selected_old_points) - set(self._accepted)
        if missing:
            raise CollectionIncomplete(
                "missing sub-shares from selected dealers: "
                + ", ".join(str(point) for point in sorted(missing))
            )
        params = self._params
        value = sum(item.reveal() for item in self._accepted.values()) % params.q
        share = Share(
            point=self._point,
            value=SecretScalar(value, modulus=params.q),
        )
        # Self-check against the derived new public commitment.
        new_commitment = self.new_public_commitment()
        if pow(params.g, share.value.reveal(), params.p) != new_commitment.evaluate(
            params, self._point
        ):
            raise ShareIntegrityError(
                "combined share does not match the new public commitment"
            )
        return share

    def advance(self) -> Share:
        """Return the new share if complete, else the previous-round share."""
        if self.is_complete():
            return self.finalize()
        if self._previous is None:
            raise CollectionIncomplete(
                "contributions are incomplete and no previous share exists"
            )
        return self._previous


def new_public_commitment(
    params: PublicParameters,
    contributions: Sequence[Contribution],
) -> Commitment:
    """Derive the new group's public commitment from the round's contributions."""
    if not contributions:
        raise ParameterError("need at least one contribution")
    dealers = [item.dealer_point for item in contributions]
    if len(set(dealers)) != len(dealers):
        raise ParameterError("duplicate contributions for the same dealer")
    if set(dealers) != set(params.selected_old_points):
        raise ParameterError(
            "contributions must cover exactly the selected dealer set"
        )
    for item in contributions:
        if item.selected_points != params.selected_old_points:
            raise ParameterError("contribution used a different selected set")
        validate_commitment(
            params,
            item.commitment,
            expected_length=params.new_threshold,
            name="commitment",
        )
        if item.round_id != contributions[0].round_id:
            raise ParameterError("contributions belong to different rounds")
    coefficients = tuple(1 for _ in contributions)
    return combine_commitments(
        params, tuple(item.commitment for item in contributions), coefficients
    )


def verify_new_group_key(
    params: PublicParameters,
    contributions: Sequence[Contribution],
    old_public_key: int,
) -> Commitment:
    """Check that the round preserved the key: ``N[0] == g^s``."""
    require_int(old_public_key, "old_public_key", ParameterError)
    if not is_in_subgroup(params, old_public_key):
        raise ParameterError("old_public_key is not in the order-q subgroup")
    commitment = new_public_commitment(params, contributions)
    if commitment.constant != old_public_key:
        raise ShareIntegrityError(
            "new public commitment does not preserve the original public key"
        )
    return commitment


def check_reconstructed_public_key(
    params: PublicParameters,
    shares: Sequence[Share],
    old_public_key: int,
) -> bool:
    """Reconstruct from a threshold of new shares and compare with ``g^s``.

    Returns ``True`` on success and raises :class:`ShareIntegrityError` on a
    mismatch.  The reconstructed secret itself is deliberately *not* returned,
    so no outward result can carry a complete private key.
    """
    from .shares import reconstruct_secret

    require_int(old_public_key, "old_public_key", ParameterError)
    if not is_in_subgroup(params, old_public_key):
        raise ParameterError("old_public_key is not in the order-q subgroup")
    secret = reconstruct_secret(params, shares)
    if pow(params.g, secret.reveal(), params.p) != old_public_key:
        raise ShareIntegrityError(
            "reconstructed secret does not match the original public key"
        )
    return True
