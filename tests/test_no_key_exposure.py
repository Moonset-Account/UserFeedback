"""Tests that no complete private key ever leaves the module.

The module's outward surfaces are checked three ways:

* ``repr``/``str``/``format`` of private values are always redacted;
* ``to_dict`` transcripts contain no secret scalar;
* ``assert_no_full_key_exposure`` rejects any structure carrying a full
  share, and accepting a full set of one round's shares is refused.
"""

from __future__ import annotations

import json
import unittest

from reshare import ExposureError
from reshare.demo import (
    ROUND1_ID,
    ROUND1_NEW_POINTS,
    build_initial_group,
    public_share,
    run_demo,
    run_round,
    round1_params,
)
from reshare.round import SubShare
from reshare.shares import (
    PublicShare,
    SecretScalar,
    Share,
    assert_no_full_key_exposure,
)


class RedactionTests(unittest.TestCase):
    def test_secret_scalar_never_prints_its_value(self):
        secret = SecretScalar(1234, modulus=10**6)
        for rendered in (repr(secret), str(secret), f"{secret}", f"{secret!r}"):
            self.assertNotIn("1234", rendered)
            self.assertIn("redacted", rendered)

    def test_share_prints_only_its_point(self):
        share = Share(point=7, value=SecretScalar(42, modulus=47))
        rendered = repr(share)
        self.assertIn("7", rendered)
        self.assertNotIn("42", rendered)
        self.assertIn("redacted", rendered)

    def test_sub_share_is_redacted(self):
        sub_share = SubShare(
            receiver_point=6, value=SecretScalar(321, modulus=47)
        )
        rendered = repr(sub_share)
        self.assertIn("6", rendered)
        self.assertNotIn("321", rendered)
        self.assertIn("redacted", rendered)

    def test_secret_scalar_is_immutable(self):
        secret = SecretScalar(5, modulus=23)
        with self.assertRaises(AttributeError):
            secret.value = 6  # type: ignore[attr-defined]

    def test_bool_is_not_accepted_as_an_int(self):
        with self.assertRaises(ValueError):
            SecretScalar(True, modulus=23)


class TranscriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first, cls.second = run_demo()

    def test_transcript_is_json_serialisable(self):
        payload = self.first.as_public()
        json.dumps(payload)
        self.assertIn("round_id", payload)
        self.assertNotIn("secret", json.dumps(payload).lower())

    def test_transcript_holds_no_secret_scalars_or_shares(self):
        for item in walk(self.first.as_public()):
            self.assertNotIsInstance(item, (SecretScalar, Share, SubShare))

    def test_contribution_dict_is_public_only(self):
        for contribution in self.first.ordered_contributions():
            payload = contribution.to_dict()
            for item in walk(payload):
                self.assertNotIsInstance(item, (SecretScalar, Share, SubShare))

    def test_delivered_sub_shares_stay_out_of_the_transcript(self):
        # Structural check: no delivered token object is reachable from the
        # transcript, and the transcript is built only from ints/strings/lists.
        transcript = self.first.as_public()
        delivered_ids = {
            id(delivery.value)
            for deliveries in self.first.deliveries.values()
            for delivery in deliveries.values()
        }
        for item in walk(transcript):
            self.assertNotIn(id(item), delivered_ids)
            self.assertNotIsInstance(item, (SecretScalar, Share, SubShare))
        self.assertTrue(delivered_ids, "sanity: there were deliveries to check")

    def test_public_share_wire_type_is_public(self):
        params = self.first.params
        for share in self.first.new_shares.values():
            wire = public_share(params, share)
            self.assertIsInstance(wire, PublicShare)
            self.assertFalse(hasattr(wire, "value"))


class ExposureGuardTests(unittest.TestCase):
    def test_guard_accepts_public_payloads(self):
        assert_no_full_key_exposure({"a": [1, 2, 3], "b": "text"})
        assert_no_full_key_exposure(PublicShare(point=1, public_value=3))

    def test_guard_rejects_any_full_share(self):
        share = Share(point=1, value=SecretScalar(19, modulus=23))
        with self.assertRaises(ExposureError):
            assert_no_full_key_exposure({"shares": [share]})

    def test_guard_rejects_a_bare_secret_scalar(self):
        with self.assertRaises(ExposureError):
            assert_no_full_key_exposure(SecretScalar(19, modulus=23))

    def test_guard_reaches_into_nested_containers(self):
        nested = {"x": {"y": (SecretScalar(1, modulus=23),)}}
        with self.assertRaises(ExposureError):
            assert_no_full_key_exposure(nested)

    def test_transcript_never_returns_the_reconstructed_secret(self):
        # check_reconstructed_public_key returns a boolean, not the secret.
        from reshare.round import check_reconstructed_public_key

        params = round1_params()
        group = build_initial_group()
        result = run_round(params, group, ROUND1_ID, seed=2024)
        answer = check_reconstructed_public_key(
            params,
            [result.new_shares[p] for p in ROUND1_NEW_POINTS[:3]],
            group.public_key,
        )
        self.assertEqual(type(answer), bool)
        self.assertNotIsInstance(answer, SecretScalar)


def walk(payload):
    """Yield every object reachable from *payload* through containers."""
    stack = [payload]
    while stack:
        item = stack.pop()
        yield item
        if isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            stack.extend(item)


if __name__ == "__main__":
    unittest.main()
