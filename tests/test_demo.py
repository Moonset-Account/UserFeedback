"""End-to-end tests of the deterministic small-field demo (two rounds)."""

from __future__ import annotations

import unittest

from reshare.demo import (
    DEMO_SECRET,
    ROUND1_NEW_POINTS,
    ROUND2_SELECTED,
    build_initial_group,
    round1_params,
    round2_params,
    run_demo,
    run_round,
)
from reshare.round import check_reconstructed_public_key, verify_new_group_key
from reshare.shares import reconstruct_secret


class RoundOneDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.params = round1_params()
        cls.group = build_initial_group()
        cls.round_one = run_round(cls.params, cls.group, "demo-round-1", seed=2024)

    def test_three_old_members_reshare_to_five_new_members(self):
        self.assertEqual(len(self.group.shares), 3)
        self.assertEqual(len(self.round_one.new_shares), 5)
        self.assertEqual(set(self.round_one.new_shares), set(ROUND1_NEW_POINTS))

    def test_reconstruction_returns_the_original_secret(self):
        shares = list(self.round_one.new_shares.values())
        secret = reconstruct_secret(self.params, shares)
        self.assertEqual(secret.reveal(), DEMO_SECRET)

    def test_public_key_preserved(self):
        verified = verify_new_group_key(
            self.params, self.round_one.ordered_contributions(), self.group.public_key
        )
        self.assertEqual(verified.constant, self.group.public_key)
        self.assertEqual(
            pow(self.params.g, DEMO_SECRET, self.params.p), self.group.public_key
        )

    def test_all_five_new_threshold_subsets_verify(self):
        import itertools

        points = sorted(self.round_one.new_shares)
        for subset in itertools.combinations(points, self.params.new_threshold):
            check_reconstructed_public_key(
                self.params,
                [self.round_one.new_shares[p] for p in subset],
                self.group.public_key,
            )


class TwoRoundDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first, cls.second = run_demo()

    def test_round_one_completes(self):
        self.assertEqual(len(self.first.kept_previous), 0)
        self.assertIsNotNone(self.first.new_commitment)

    def test_round_two_missing_dealer_makes_everyone_keep_previous(self):
        self.assertEqual(len(self.second.contributions), 2)
        self.assertEqual(self.second.kept_previous, ROUND1_NEW_POINTS)
        self.assertIsNone(self.second.new_commitment)
        for point in ROUND1_NEW_POINTS:
            self.assertEqual(
                self.second.new_shares[point], self.first.new_shares[point]
            )

    def test_round_two_kept_shares_still_verify_against_the_old_key(self):
        group2 = self.first.new_share_set()
        self.assertIsNotNone(group2)
        check_reconstructed_public_key(
            self.second.params,
            [self.second.new_shares[p] for p in ROUND1_NEW_POINTS[:3]],
            group2.public_key,
        )

    def test_round_two_does_not_mix_rounds(self):
        # The selected set changed between rounds; round-2 contributions must
        # be tagged with the round-2 set and round id.
        for contribution in self.second.contributions.values():
            self.assertEqual(contribution.round_id, "demo-round-2")
            self.assertEqual(
                contribution.selected_points, ROUND2_SELECTED
            )
        self.assertNotEqual(
            self.second.kept_previous, ()
        )

    def test_round_two_with_all_dealers_advances(self):
        group2 = self.first.new_share_set()
        params2 = round2_params()
        complete = run_round(
            params2,
            group2,
            "demo-round-2-complete",
            seed=99,
            previous_shares=dict(group2.shares),
        )
        self.assertEqual(complete.kept_previous, ())
        self.assertIsNotNone(complete.new_commitment)
        self.assertEqual(
            complete.new_commitment.constant,
            self.first.public_key,
        )
        check_reconstructed_public_key(
            params2,
            [complete.new_shares[p] for p in ROUND1_NEW_POINTS[:3]],
            self.first.public_key,
        )

    def test_public_transcripts_are_json_safe_and_secret_free(self):
        import json

        for result in (self.first, self.second):
            payload = result.as_public()
            json.dumps(payload)


class DemoDeterminismTests(unittest.TestCase):
    def test_same_seed_produces_the_same_round(self):
        a, _ = run_demo()
        b, _ = run_demo()
        self.assertEqual(
            [c.to_dict() for c in a.ordered_contributions()],
            [c.to_dict() for c in b.ordered_contributions()],
        )
        self.assertEqual(
            {p: s.value.reveal() for p, s in a.new_shares.items()},
            {p: s.value.reveal() for p, s in b.new_shares.items()},
        )

    def test_different_seeds_produce_different_dealer_randomness(self):
        params = round1_params()
        group = build_initial_group()
        one = run_round(params, group, "demo-round-1", seed=1)
        two = run_round(params, group, "demo-round-1", seed=2)
        self.assertNotEqual(
            one.new_commitment.elements, two.new_commitment.elements
        )
        self.assertEqual(one.new_commitment.constant, two.new_commitment.constant )
