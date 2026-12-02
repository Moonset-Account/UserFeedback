"""Tests for the happy-path resharing protocol on the small field."""

from __future__ import annotations

import unittest

from reshare.demo import (
    ROUND1_ID,
    ROUND1_NEW_POINTS,
    ROUND1_SELECTED,
    build_initial_group,
    public_value,
    round1_params,
    run_round,
)
from reshare.errors import ReconstructionError
from reshare.round import (
    check_reconstructed_public_key,
    new_public_commitment,
    verify_new_group_key,
)
from reshare.shares import reconstruct_secret


class HappyPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.params = round1_params()
        cls.group = build_initial_group()
        cls.result = run_round(cls.params, cls.group, ROUND1_ID, seed=2024)

    def test_every_new_member_gets_a_share_matching_the_new_commitment(self):
        commitment = self.result.new_commitment
        self.assertIsNotNone(commitment)
        for point, share in self.result.new_shares.items():
            self.assertEqual(
                pow(self.params.g, share.value.reveal(), self.params.p),
                commitment.evaluate(self.params, point),
            )

    def test_public_key_is_preserved(self):
        self.assertEqual(self.group.public_key, 3)  # g^19 mod 47
        verified = verify_new_group_key(
            self.params, self.result.ordered_contributions(), self.group.public_key
        )
        self.assertEqual(verified.constant, self.group.public_key)
        self.assertEqual(verified.elements, self.result.new_commitment.elements)

    def test_any_threshold_subset_reconstructs_the_public_key(self):
        shares = list(self.result.new_shares.values())
        threshold = self.params.new_threshold
        import itertools

        for subset in itertools.combinations(shares, threshold):
            check_reconstructed_public_key(
                self.params, list(subset), self.group.public_key
            )

    def test_fewer_than_threshold_cannot_reconstruct(self):
        shares = [
            self.result.new_shares[point] for point in ROUND1_NEW_POINTS[:2]
        ]
        with self.assertRaises(ReconstructionError):
            reconstruct_secret(self.params, shares)

    def test_too_many_shares_does_not_break_reconstruction(self):
        shares = list(self.result.new_shares.values())
        secret = reconstruct_secret(self.params, shares)
        self.assertEqual(
            pow(self.params.g, secret.reveal(), self.params.p), self.group.public_key
        )

    def test_new_commitment_is_the_plain_product_of_contributions(self):
        contributions = self.result.ordered_contributions()
        derived = new_public_commitment(self.params, contributions)
        self.assertEqual(derived.elements, self.result.new_commitment.elements)

    def test_new_members_do_not_get_old_coordinates(self):
        self.assertFalse(set(self.result.new_shares) & set(ROUND1_SELECTED))
        self.assertEqual(set(self.result.new_shares), set(ROUND1_NEW_POINTS))

    def test_share_scalars_differ_from_the_secret(self):
        # Sanity check that the combined shares really are new random-looking
        # values and not the secret itself.
        for share in self.result.new_shares.values():
            self.assertNotEqual(share.value.reveal(), 19)

    def test_public_view_contains_no_private_scalars(self):
        transcript = self.result.as_public()

        def walk(payload):
            stack = [payload]
            while stack:
                item = stack.pop()
                yield item
                if isinstance(item, dict):
                    stack.extend(item.keys())
                    stack.extend(item.values())
                elif isinstance(item, (list, tuple, set, frozenset)):
                    stack.extend(item)

        from reshare.shares import SecretScalar, Share

        for item in walk(transcript):
            self.assertNotIsInstance(item, (SecretScalar, Share))

    def test_public_value_helper_agrees(self):
        for point, share in self.result.new_shares.items():
            self.assertEqual(
                public_value(self.params, share),
                self.result.new_commitment.evaluate(self.params, point),
            )


if __name__ == "__main__":
    unittest.main()
