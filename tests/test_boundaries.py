"""Boundary and interleaving scenarios: incomplete rounds, forged pieces, round mixing."""

from __future__ import annotations

import random
import unittest

from reshare.demo import (
    DEMO_Q,
    ROUND1_ID,
    ROUND1_NEW_POINTS,
    ROUND1_SELECTED,
    build_initial_group,
    round1_params,
    run_round,
)
from reshare.errors import (
    CollectionIncomplete,
    ContributionError,
    DealerError,
    ParameterError,
    PointError,
    ShareIntegrityError,
)
from reshare.params import Commitment, PublicParameters
from reshare.round import Contribution, Dealer, Receiver, SubShare
from reshare.shares import SecretScalar, Share


def make_dealer(params, group, point, round_id=ROUND1_ID):
    return Dealer(
        params,
        round_id,
        point,
        group.share_for(point),
        group.commitment,
        group.public_key,
    )


def make_receiver(params, group, point, round_id=ROUND1_ID, previous=None):
    return Receiver(
        params,
        round_id,
        point,
        group.commitment,
        previous_share=previous,
    )


class IncompleteCollectionTests(unittest.TestCase):
    """A missing piece of the same round must leave the old share in place."""

    def setUp(self):
        self.params = round1_params()
        self.group = build_initial_group()

    def test_one_missing_dealer_keeps_the_previous_share(self):
        # Old shares double as "previous" shares for the new coordinates only
        # if those coordinates existed before; here they do not, so we seed the
        # receivers with distinguishable placeholder shares from the old group.
        previous = {
            point: self.group.share_for(point)
            for point in ROUND1_NEW_POINTS
            if self.group.has_point(point)
        }
        # New coordinates never had shares, so use fresh placeholders.
        previous = {
            point: Share(
                point=point,
                value=SecretScalar(7 + point, modulus=self.params.q),
            )
            for point in ROUND1_NEW_POINTS
        }
        rng = random.Random(5)
        dealers = [make_dealer(self.params, self.group, p) for p in ROUND1_SELECTED]
        contributions, deliveries = {}, {}
        for dealer, point in zip(dealers, ROUND1_SELECTED):
            contributions[point], deliveries[point] = dealer.contribute(rng)
        # Drop dealer 2's contribution for every receiver.
        missing = ROUND1_SELECTED[1]
        del contributions[missing]
        del deliveries[missing]

        for point in ROUND1_NEW_POINTS:
            receiver = make_receiver(
                self.params, self.group, point, previous=previous[point]
            )
            for dealer_point in contributions:
                receiver.accept(
                    contributions[dealer_point], deliveries[dealer_point][point]
                )
            result = receiver.advance()
            self.assertFalse(receiver.is_complete())
            self.assertEqual(result, previous[point])
            self.assertEqual(result.value.reveal(), (7 + point) % self.params.q)

    def test_missing_and_no_previous_share_raises(self):
        rng = random.Random(6)
        dealer = make_dealer(self.params, self.group, ROUND1_SELECTED[0])
        contribution, deliveries = dealer.contribute(rng)
        receiver = make_receiver(
            self.params, self.group, ROUND1_NEW_POINTS[0], previous=None
        )
        receiver.accept(contribution, deliveries[ROUND1_NEW_POINTS[0]])
        self.assertFalse(receiver.is_complete())
        with self.assertRaises(CollectionIncomplete):
            receiver.advance()

    def test_finalize_refuses_an_incomplete_collection(self):
        rng = random.Random(7)
        dealer = make_dealer(self.params, self.group, ROUND1_SELECTED[0])
        contribution, deliveries = dealer.contribute(rng)
        receiver = make_receiver(self.params, self.group, ROUND1_NEW_POINTS[1])
        receiver.accept(contribution, deliveries[ROUND1_NEW_POINTS[1]])
        with self.assertRaises(CollectionIncomplete):
            receiver.finalize()

    def test_missing_piece_from_one_dealer_only_for_one_receiver(self):
        # Dealer 1 omits receiver 4 but serves everybody else; receiver 4 keeps
        # its previous share while all others advance.  No subset is combined
        # for receiver 4.
        previous = {
            point: Share(
                point=point, value=SecretScalar(3 + point, modulus=self.params.q)
            )
            for point in ROUND1_NEW_POINTS
        }
        rng = random.Random(8)
        contributions, deliveries = {}, {}
        for point in ROUND1_SELECTED:
            dealer = make_dealer(self.params, self.group, point)
            targets = tuple(p for p in ROUND1_NEW_POINTS if p != ROUND1_NEW_POINTS[0])
            contributions[point], deliveries[point] = dealer.contribute(rng, targets)

        receivers = {}
        for point in ROUND1_NEW_POINTS:
            receiver = make_receiver(
                self.params, self.group, point, previous=previous[point]
            )
            for dealer_point in ROUND1_SELECTED:
                if point in deliveries[dealer_point]:
                    receiver.accept(
                        contributions[dealer_point],
                        deliveries[dealer_point][point],
                    )
            receivers[point] = receiver

        first = ROUND1_NEW_POINTS[0]
        self.assertEqual(receivers[first].advance(), previous[first])
        self.assertFalse(receivers[first].is_complete())
        for point in ROUND1_NEW_POINTS[1:]:
            self.assertTrue(receivers[point].is_complete())
class ForgedContributionTests(unittest.TestCase):
    def setUp(self):
        self.params = round1_params()
        self.group = build_initial_group()
        self.rng = random.Random(9)
        self.dealer = make_dealer(self.params, self.group, ROUND1_SELECTED[0])
        self.contribution, self.deliveries = self.dealer.contribute(self.rng)
        self.receiver_point = ROUND1_NEW_POINTS[0]

    def receiver(self, point=None, round_id=ROUND1_ID, previous=None):
        return make_receiver(
            self.params,
            self.group,
            point or self.receiver_point,
            round_id=round_id,
            previous=previous,
        )

    def test_a_tampered_sub_share_is_rejected(self):
        receiver = self.receiver()
        genuine = self.deliveries[self.receiver_point]
        forged = SubShare(
            receiver_point=genuine.receiver_point,
            value=SecretScalar(genuine.value.reveal() + 1, modulus=DEMO_Q),
        )
        with self.assertRaises(ContributionError):
            receiver.accept(self.contribution, forged)
        self.assertEqual(receiver.accepted_dealers, ())

    def test_a_tampered_constant_commitment_is_rejected(self):
        receiver = self.receiver()
        elements = list(self.contribution.commitment.elements)
        elements[0] = elements[0] * self.params.g % self.params.p
        forged = Contribution(
            round_id=self.contribution.round_id,
            dealer_point=self.contribution.dealer_point,
            selected_points=self.contribution.selected_points,
            commitment=Commitment(tuple(elements)),
            receivers=self.contribution.receivers,
        )
        with self.assertRaises(ContributionError) as caught:
            receiver.accept(forged, self.deliveries[self.receiver_point])
        self.assertIn("old public commitment", str(caught.exception))

    def test_a_commitment_of_the_wrong_degree_is_rejected(self):
        receiver = self.receiver()
        forged = Contribution(
            round_id=self.contribution.round_id,
            dealer_point=self.contribution.dealer_point,
            selected_points=self.contribution.selected_points,
            commitment=Commitment((self.contribution.commitment.constant,)),
            receivers=self.contribution.receivers,
        )
        with self.assertRaises(ContributionError):
            receiver.accept(forged, self.deliveries[self.receiver_point])

    def test_commitment_outside_the_subgroup_is_rejected(self):
        receiver = self.receiver()
        forged = Contribution(
            round_id=self.contribution.round_id,
            dealer_point=self.contribution.dealer_point,
            selected_points=self.contribution.selected_points,
            commitment=Commitment((5, self.contribution.commitment.elements[1])),
            receivers=self.contribution.receivers,
        )
        with self.assertRaises(ContributionError):
            receiver.accept(forged, self.deliveries[self.receiver_point])

    def test_a_different_round_is_rejected(self):
        receiver = self.receiver()
        forged = Contribution(
            round_id="other-round",
            dealer_point=self.contribution.dealer_point,
            selected_points=self.contribution.selected_points,
            commitment=self.contribution.commitment,
            receivers=self.contribution.receivers,
        )
        with self.assertRaises(ContributionError) as caught:
            receiver.accept(forged, self.deliveries[self.receiver_point])
        self.assertIn("different round", str(caught.exception))

    def test_a_different_selected_set_is_rejected(self):
        # Dealer 1 recalculates with selected set {1, 2}; receiver expects {1,2,3}.
        params_alt = PublicParameters(
            p=self.params.p,
            q=self.params.q,
            g=self.params.g,
            old_points=self.params.old_points,
            new_points=self.params.new_points,
            old_threshold=self.params.old_threshold,
            new_threshold=self.params.new_threshold,
            selected_old_points=(1, 2),
        )
        dealer = make_dealer(params_alt, self.group, 1)
        contribution, deliveries = dealer.contribute(random.Random(10))
        receiver = self.receiver()
        with self.assertRaises(ContributionError) as caught:
            receiver.accept(contribution, deliveries[self.receiver_point])
        self.assertIn("different selected dealer set", str(caught.exception))

    def test_a_sub_share_addressed_elsewhere_is_rejected(self):
        receiver = self.receiver()
        other_point = ROUND1_NEW_POINTS[1]
        forged = SubShare(
            receiver_point=other_point,
            value=self.deliveries[other_point].value,
        )
        with self.assertRaises(ContributionError):
            receiver.accept(self.contribution, forged)

    def test_receiver_outside_the_target_list_is_rejected(self):
        receiver = self.receiver(point=ROUND1_NEW_POINTS[-1])
        with self.assertRaises(ContributionError):
            receiver.accept(
                self.contribution, self.deliveries[self.receiver_point]
            )

    def test_a_dealer_from_another_point_is_rejected(self):
        receiver = self.receiver()
        contribution = Contribution(
            round_id=self.contribution.round_id,
            dealer_point=ROUND1_NEW_POINTS[0],  # not an old member
            selected_points=self.contribution.selected_points,
            commitment=self.contribution.commitment,
            receivers=self.contribution.receivers,
        )
        with self.assertRaises(ContributionError):
            receiver.accept(contribution, self.deliveries[self.receiver_point])

    def test_duplicate_acceptance_is_rejected(self):
        receiver = self.receiver()
        receiver.accept(self.contribution, self.deliveries[self.receiver_point])
        with self.assertRaises(ContributionError):
            receiver.accept(self.contribution, self.deliveries[self.receiver_point])

    def test_receiver_cannot_be_constructed_for_an_old_point(self):
        with self.assertRaises(PointError):
            Receiver(
                self.params,
                ROUND1_ID,
                ROUND1_SELECTED[0],
                self.group.commitment,
            )


class DealerBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.params = round1_params()
        self.group = build_initial_group()

    def test_unselected_member_cannot_deal(self):
        # Point 4 exists but is not an old member at all.
        with self.assertRaises(DealerError):
            Dealer(
                self.params,
                ROUND1_ID,
                4,
                Share(point=4, value=SecretScalar(1, modulus=self.params.q)),
                self.group.commitment,
                self.group.public_key,
            )

    def test_dealer_share_must_match_its_point(self):
        wrong = self.group.share_for(1)
        with self.assertRaises(DealerError):
            Dealer(
                self.params,
                ROUND1_ID,
                2,
                wrong,
                self.group.commitment,
                self.group.public_key,
            )

    def test_dealer_share_must_match_the_old_commitment(self):
        forged = Share(point=1, value=SecretScalar(999, modulus=self.params.q))
        with self.assertRaises(DealerError) as caught:
            Dealer(
                self.params,
                ROUND1_ID,
                1,
                forged,
                self.group.commitment,
                self.group.public_key,
            )
        self.assertIn("old public commitment", str(caught.exception))

    def test_old_commitment_of_wrong_degree_is_rejected(self):
        with self.assertRaises(DealerError):
            Dealer(
                self.params,
                ROUND1_ID,
                1,
                self.group.share_for(1),
                Commitment((self.group.commitment.elements[0],)),
                self.group.public_key,
            )

    def test_public_key_must_be_the_commitment_constant(self):
        with self.assertRaises(DealerError):
            Dealer(
                self.params,
                ROUND1_ID,
                1,
                self.group.share_for(1),
                self.group.commitment,
                self.group.commitment.elements[1],
            )

    def test_receivers_must_be_new_members(self):
        dealer = make_dealer(self.params, self.group, 1)
        with self.assertRaises(PointError):
            dealer.contribute(random.Random(1), (1, 2))
        with self.assertRaises(PointError):
            dealer.contribute(random.Random(1), (4, 4))
        with self.assertRaises(PointError):
            dealer.contribute(random.Random(1), (0, 4))

    def test_constant_term_is_the_weighted_old_share(self):
        dealer = make_dealer(self.params, self.group, 1)
        contribution, _ = dealer.contribute(random.Random(11))
        old_share = self.group.share_for(1).value.reveal()
        lam = self.params.lagrange_coefficient(1)
        self.assertEqual(
            contribution.commitment.constant,
            pow(self.params.g, old_share * lam % DEMO_Q, self.params.p),
        )

    def test_every_dealer_of_the_same_round_agrees_on_the_set(self):
        rng = random.Random(12)
        sets = []
        for point in ROUND1_SELECTED:
            dealer = make_dealer(self.params, self.group, point)
            contribution, _ = dealer.contribute(rng)
            sets.append(contribution.selected_points)
        self.assertEqual(set(sets), {self.params.selected_old_points})


class RoundMixingTests(unittest.TestCase):
    """Contributions from different rounds/sets must not be combined."""

    def setUp(self):
        params = round1_params()
        group = build_initial_group()
        self.r1 = run_round(params, group, ROUND1_ID, seed=2024)
        self.group = group
        self.params = params

    def test_new_commitment_refuses_contributions_from_different_rounds(self):
        from reshare.round import new_public_commitment

        contributions = self.r1.ordered_contributions()
        forged = Contribution(
            round_id="another-round",
            dealer_point=contributions[0].dealer_point,
            selected_points=contributions[0].selected_points,
            commitment=contributions[0].commitment,
            receivers=contributions[0].receivers,
        )
        with self.assertRaises(ParameterError):
            new_public_commitment(self.params, [forged, *contributions[1:]])

    def test_new_commitment_refuses_a_partial_dealer_set(self):
        from reshare.round import new_public_commitment

        with self.assertRaises(ParameterError):
            new_public_commitment(
                self.params, self.r1.ordered_contributions()[:-1]
            )

    def test_new_commitment_refuses_duplicates(self):
        from reshare.round import new_public_commitment

        contributions = self.r1.ordered_contributions()
        with self.assertRaises(ParameterError):
            new_public_commitment(self.params, [contributions[0], contributions[0]])

    def test_verify_new_group_key_rejects_a_swapped_key(self):
        from reshare.round import verify_new_group_key

        wrong_key = pow(self.params.g, 11, self.params.p)
        self.assertNotEqual(wrong_key, self.group.public_key)
        with self.assertRaises(ShareIntegrityError):
            verify_new_group_key(
                self.params, self.r1.ordered_contributions(), wrong_key
            )


class ThresholdBoundaryTests(unittest.TestCase):
    def test_threshold_one_round(self):
        # Old threshold 1: a single selected dealer alone carries the secret.
        # New threshold 1: the new polynomial is a constant.
        params = PublicParameters(
            p=47,
            q=23,
            g=2,
            old_points=(1, 2, 3),
            new_points=(4, 6, 8),
            old_threshold=1,
            new_threshold=1,
            selected_old_points=(1,),
        )
        group = build_initial_group(secret=5, coefficients=(5,))
        result = run_round(params, group, "t1", seed=3)
        self.assertEqual(result.new_commitment.elements, group.commitment.elements)
        for point, share in result.new_shares.items():
            self.assertEqual(share.value.reveal(), 5)
        self.assertEqual(group.public_key, pow(2, 5, 47))

    def test_new_threshold_above_old_threshold(self):
        # A 2-of-3 old group may hand out a 4-of-5 new sharing.
        params = PublicParameters(
            p=47,
            q=23,
            g=2,
            old_points=(1, 2, 3),
            new_points=(4, 6, 8, 10, 12),
            old_threshold=2,
            new_threshold=4,
            selected_old_points=(1, 2, 3),
        )
        group = build_initial_group()
        result = run_round(params, group, "t2", seed=4)
        self.assertEqual(len(result.new_commitment), 4)
        from reshare.round import check_reconstructed_public_key

        check_reconstructed_public_key(
            params,
            [result.new_shares[p] for p in (4, 6, 8, 10)],
            group.public_key,
        )
        with self.assertRaises(Exception):
            check_reconstructed_public_key(
                params, [result.new_shares[4], result.new_shares[6]], group.public_key
            )

    def test_new_threshold_equal_to_old_threshold(self):
        params = PublicParameters(
            p=47,
            q=23,
            g=2,
            old_points=(1, 2, 3),
            new_points=(4, 6, 8, 10, 12),
            old_threshold=2,
            new_threshold=2,
            selected_old_points=(1, 2),
        )
        group = build_initial_group()
        result = run_round(params, group, "t3", seed=6)
        self.assertEqual(len(result.new_commitment), 2)
        from reshare.round import check_reconstructed_public_key

        check_reconstructed_public_key(
            params, [result.new_shares[4], result.new_shares[8]], group.public_key
        )

    def test_selected_subset_smaller_than_old_group(self):
        # Only {1,2} deal although the old group has 3 members; the coefficients
        # are about zero over exactly that set.
        params = PublicParameters(
            p=47,
            q=23,
            g=2,
            old_points=(1, 2, 3),
            new_points=(4, 6, 8),
            old_threshold=2,
            new_threshold=2,
            selected_old_points=(1, 2),
        )
        group = build_initial_group()
        result = run_round(params, group, "t4", seed=7)
        self.assertEqual(set(result.contributions), {1, 2})
        self.assertEqual(result.new_commitment.constant, group.public_key)

    def test_old_commitment_length_equals_threshold(self):
        # A threshold d means d coefficients: constant plus d-1 random ones.
        group = build_initial_group()
        self.assertEqual(len(group.commitment), 2)
        params = round1_params()
        dealer = make_dealer(params, group, 1)
        contribution, _ = dealer.contribute(random.Random(13))
        self.assertEqual(len(contribution.commitment), params.new_threshold)


if __name__ == "__main__":
    unittest.main()
