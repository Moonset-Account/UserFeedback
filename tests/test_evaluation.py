import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from secure_update.model import (  # noqa: E402
    DatabaseState,
    EntrySet,
    Image,
)
from secure_update.planner import (  # noqa: E402
    PATH_ISSUER_REVOKED,
    PATH_ISSUER_UNTRUSTED,
    PATH_TRUSTED,
    REASON_ALLOWED_DIGEST,
    REASON_DIGEST_REVOKED,
    REASON_NO_TRUSTED_PATH,
    REASON_VALID_SIGNATURE,
    evaluate_bootability,
    evaluate_signature_path,
)


def state(
    allow_digests=(),
    allow_issuers=(),
    revoked_digests=(),
    revoked_issuers=(),
):
    return DatabaseState(
        allow_digests=EntrySet(allow_digests),
        allow_issuers=EntrySet(allow_issuers),
        revoked_digests=EntrySet(revoked_digests),
        revoked_issuers=EntrySet(revoked_issuers),
    )


class SignaturePathTests(unittest.TestCase):
    def test_trusted_revoked_untrusted_classification(self):
        db = state(
            allow_issuers=["iss-a", "iss-b"],
            revoked_issuers=["iss-b"],
        )
        trusted = evaluate_signature_path("iss-a", db)
        self.assertTrue(trusted.valid)
        self.assertEqual(trusted.reason, PATH_TRUSTED)

        # An issuer that is both allowed and revoked is revoked: revocation
        # vetoes this signature path.
        revoked = evaluate_signature_path("iss-b", db)
        self.assertFalse(revoked.valid)
        self.assertEqual(revoked.reason, PATH_ISSUER_REVOKED)

        untrusted = evaluate_signature_path("iss-z", db)
        self.assertFalse(untrusted.valid)
        self.assertEqual(untrusted.reason, PATH_ISSUER_UNTRUSTED)


class BootabilityPrecedenceTests(unittest.TestCase):
    def test_revoked_digest_vetoes_even_when_allowed_and_signed(self):
        image = Image("d1", signed_by=("iss-a",))
        db = state(
            allow_digests=["d1"],
            allow_issuers=["iss-a"],
            revoked_digests=["d1"],
        )
        decision = evaluate_bootability(image, db)
        self.assertFalse(decision.bootable)
        self.assertEqual(decision.reason, REASON_DIGEST_REVOKED)
        self.assertTrue(decision.digest_revoked)
        self.assertTrue(decision.digest_allowed)
        # Signature paths are still recorded as evidence.
        self.assertEqual(decision.paths[0].reason, PATH_TRUSTED)

    def test_allowed_digest_boots_without_any_signature(self):
        image = Image("d2")
        db = state(allow_digests=["d2"])
        decision = evaluate_bootability(image, db)
        self.assertTrue(decision.bootable)
        self.assertEqual(decision.reason, REASON_ALLOWED_DIGEST)
        self.assertEqual(decision.paths, ())

    def test_single_valid_signature_is_enough(self):
        image = Image("d3", signed_by=("iss-a",))
        db = state(allow_issuers=["iss-a"])
        decision = evaluate_bootability(image, db)
        self.assertTrue(decision.bootable)
        self.assertEqual(decision.reason, REASON_VALID_SIGNATURE)
        self.assertEqual(len(decision.valid_paths), 1)

    def test_multi_signed_issuer_revocation_only_kills_that_path(self):
        image = Image("d4", signed_by=("iss-bad", "iss-good"))
        db = state(
            allow_issuers=["iss-bad", "iss-good"],
            revoked_issuers=["iss-bad"],
        )
        decision = evaluate_bootability(image, db)
        reasons = {path.issuer: path for path in decision.paths}
        self.assertFalse(reasons["iss-bad"].valid)
        self.assertTrue(reasons["iss-good"].valid)
        # One surviving path keeps the whole image bootable.
        self.assertTrue(decision.bootable)
        self.assertEqual(decision.reason, REASON_VALID_SIGNATURE)

    def test_all_paths_revoked_rejects_image(self):
        image = Image("d5", signed_by=("iss-bad",))
        db = state(
            allow_issuers=["iss-bad"],
            revoked_issuers=["iss-bad"],
        )
        decision = evaluate_bootability(image, db)
        self.assertFalse(decision.bootable)
        self.assertEqual(decision.reason, REASON_NO_TRUSTED_PATH)

    def test_untrusted_signature_paths_reject_image(self):
        image = Image("d6", signed_by=("iss-x", "iss-y"))
        db = state(allow_issuers=["iss-z"])
        decision = evaluate_bootability(image, db)
        self.assertFalse(decision.bootable)
        self.assertEqual(decision.reason, REASON_NO_TRUSTED_PATH)
        self.assertEqual(decision.valid_paths, ())

    def test_unsigned_and_unlisted_image_rejected(self):
        image = Image("d7")
        decision = evaluate_bootability(image, state())
        self.assertFalse(decision.bootable)
        self.assertEqual(decision.reason, REASON_NO_TRUSTED_PATH)

    def test_digest_revocation_does_not_depend_on_signatures(self):
        image = Image("d8")
        db = state(
            allow_digests=["d8"],
            revoked_digests=["d8"],
        )
        decision = evaluate_bootability(image, db)
        self.assertFalse(decision.bootable)
        self.assertEqual(decision.reason, REASON_DIGEST_REVOKED)


if __name__ == "__main__":
    unittest.main()
