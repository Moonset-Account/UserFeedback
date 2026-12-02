"""Reusable small-field fixture: old 2-of-3 group reshared into a new 5-member group.

Everything is deterministic and tiny so the arithmetic can be checked by hand:
``p = 47``, ``q = 23``, ``g = 2`` (order 23 modulo 47).

Round 1
    old members 1, 2, 3 with threshold 2 (polynomial ``f(x) = 19 + 3x``);
    selected dealers 1, 2, 3 (all of them);
    new members 4, 6, 8, 10, 12 with threshold 3.

Round 2 (optional second demo)
    the five members from round 1 become the old group; a 3-subset
    ``(4, 6, 8)`` deals to the same five coordinates with threshold 3.
    Skipping one dealer shows the "keep the previous share" branch.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .params import Commitment, PublicParameters
from .round import (
    Contribution,
    Dealer,
    Receiver,
    SubShare,
    new_public_commitment,
)
from .shares import PublicShare, Share, SecretScalar, assert_no_full_key_exposure

DEMO_P = 47
DEMO_Q = 23
DEMO_G = 2

DEMO_SECRET = 19
DEMO_OLD_COEFFICIENTS = (19, 3)          # f(x) = 19 + 3x, threshold 2

ROUND1_OLD_POINTS = (1, 2, 3)
ROUND1_NEW_POINTS = (4, 6, 8, 10, 12)
ROUND1_SELECTED = (1, 2, 3)
ROUND1_OLD_THRESHOLD = 2
ROUND1_NEW_THRESHOLD = 3
ROUND1_ID = "demo-round-1"

ROUND2_SELECTED = (4, 6, 8)
ROUND2_THRESHOLD = 3
ROUND2_ID = "demo-round-2"


def round1_params() -> PublicParameters:
    return PublicParameters(
        p=DEMO_P,
        q=DEMO_Q,
        g=DEMO_G,
        old_points=ROUND1_OLD_POINTS,
        new_points=ROUND1_NEW_POINTS,
        old_threshold=ROUND1_OLD_THRESHOLD,
        new_threshold=ROUND1_NEW_THRESHOLD,
        selected_old_points=ROUND1_SELECTED,
    )


def round2_params() -> PublicParameters:
    """The round-1 new group becomes the old group for round 2."""
    return PublicParameters(
        p=DEMO_P,
        q=DEMO_Q,
        g=DEMO_G,
        old_points=ROUND1_NEW_POINTS,
        new_points=ROUND1_NEW_POINTS,
        old_threshold=ROUND1_NEW_THRESHOLD,
        new_threshold=ROUND2_THRESHOLD,
        selected_old_points=ROUND2_SELECTED,
    )


def evaluate(coefficients: tuple[int, ...], x: int, q: int = DEMO_Q) -> int:
    acc = 0
    for coefficient in reversed(coefficients):
        acc = (acc * x + coefficient) % q
    return acc


@dataclass(frozen=True)
class ShareSet:
    """What one group knows about itself: public commitment, key and shares."""

    commitment: Commitment
    public_key: int
    shares: dict[int, Share]

    def share_for(self, point: int) -> Share:
        return self.shares[point]

    def has_point(self, point: int) -> bool:
        return point in self.shares


def build_initial_group(
    secret: int = DEMO_SECRET,
    coefficients: tuple[int, ...] = DEMO_OLD_COEFFICIENTS,
) -> ShareSet:
    """Construct the round-1 old group's shares and commitment."""
    params = round1_params()
    commitment = Commitment(
        tuple(pow(params.g, coefficient, params.p) for coefficient in coefficients)
    )
    shares = {
        point: Share(
            point=point,
            value=SecretScalar(evaluate(coefficients, point), modulus=params.q),
        )
        for point in params.old_points
    }
    return ShareSet(
        commitment=commitment,
        public_key=commitment.constant,
        shares=shares,
    )


@dataclass
class RoundResult:
    """Every artefact of one resharing round."""

    params: PublicParameters
    round_id: str
    commitment_in: Commitment
    public_key: int
    contributions: dict[int, Contribution] = field(default_factory=dict)
    deliveries: dict[int, dict[int, SubShare]] = field(default_factory=dict)
    new_shares: dict[int, Share] = field(default_factory=dict)
    kept_previous: tuple[int, ...] = ()
    new_commitment: Commitment | None = None

    # --- public view -------------------------------------------------------
    def transcript(self) -> dict:
        return {
            "round_id": self.round_id,
            "p": self.params.p,
            "q": self.params.q,
            "g": self.params.g,
            "old_points": list(self.params.old_points),
            "new_points": list(self.params.new_points),
            "selected_points": list(self.params.selected_old_points),
            "old_threshold": self.params.old_threshold,
            "new_threshold": self.params.new_threshold,
            "public_key": self.public_key,
            "old_commitment": list(self.commitment_in.elements),
            "new_commitment": (
                None
                if self.new_commitment is None
                else list(self.new_commitment.elements)
            ),
            "kept_previous": list(self.kept_previous),
            "contributions": [
                self.contributions[point].to_dict()
                for point in sorted(self.contributions)
            ],
        }

    def as_public(self) -> dict:
        assert_no_full_key_exposure(self.transcript())
        return self.transcript()

    def ordered_contributions(self) -> list[Contribution]:
        return [self.contributions[point] for point in sorted(self.contributions)]

    def new_share_set(self) -> ShareSet | None:
        if self.new_commitment is None:
            return None
        return ShareSet(
            commitment=self.new_commitment,
            public_key=self.new_commitment.constant,
            shares=dict(self.new_shares),
        )


def run_round(
    params: PublicParameters,
    incoming: ShareSet,
    round_id: str,
    *,
    seed: int = 2024,
    skip_dealers: tuple[int, ...] = (),
    previous_shares: dict[int, Share] | None = None,
    receivers: tuple[int, ...] | None = None,
) -> RoundResult:
    """Run one complete resharing round over ``params``.

    ``incoming`` is the old group's view (shares of the old polynomial plus
    its commitment).  ``previous_shares`` maps new coordinates to the shares
    those members held in the previous round; it drives the fallback branch.
    """
    rng = random.Random(seed)
    contributions: dict[int, Contribution] = {}
    deliveries: dict[int, dict[int, SubShare]] = {}

    for dealer_point in params.selected_old_points:
        if dealer_point in skip_dealers:
            continue
        dealer = Dealer(
            params,
            round_id,
            dealer_point,
            incoming.share_for(dealer_point),
            incoming.commitment,
            incoming.public_key,
        )
        contribution, sub_shares = dealer.contribute(rng, receivers)
        contributions[dealer_point] = contribution
        deliveries[dealer_point] = sub_shares

    new_shares: dict[int, Share] = {}
    kept: list[int] = []
    previous_shares = previous_shares or {}
    for point in params.new_points:
        receiver = Receiver(
            params,
            round_id,
            point,
            incoming.commitment,
            previous_share=previous_shares.get(point),
        )
        for dealer_point in sorted(contributions):
            if point in deliveries[dealer_point]:
                receiver.accept(
                    contributions[dealer_point], deliveries[dealer_point][point]
                )
        share = receiver.advance()
        new_shares[point] = share
        if not receiver.is_complete():
            kept.append(point)

    derived: Commitment | None = None
    if all(point in contributions for point in params.selected_old_points):
        derived = new_public_commitment(params, [contributions[p] for p in sorted(contributions)])

    return RoundResult(
        params=params,
        round_id=round_id,
        commitment_in=incoming.commitment,
        public_key=incoming.public_key,
        contributions=contributions,
        deliveries=deliveries,
        new_shares=new_shares,
        kept_previous=tuple(kept),
        new_commitment=derived,
    )


def run_demo() -> tuple[RoundResult, RoundResult]:
    """Round 1 (3 -> 5 members) then round 2 with one dealer missing."""
    params1 = round1_params()
    group1 = build_initial_group()
    result1 = run_round(params1, group1, ROUND1_ID, seed=2024)

    params2 = round2_params()
    assert result1.new_share_set() is not None
    group2 = result1.new_share_set()
    result2 = run_round(
        params2,
        group2,
        ROUND2_ID,
        seed=99,
        skip_dealers=(ROUND2_SELECTED[-1],),
        previous_shares=dict(group2.shares),
    )
    return result1, result2


def public_value(params: PublicParameters, share: Share) -> int:
    return pow(params.g, share.value.reveal(), params.p)


def public_share(params: PublicParameters, share: Share) -> PublicShare:
    return PublicShare(point=share.point, public_value=public_value(params, share))
