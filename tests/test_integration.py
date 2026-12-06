import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from secure_update.model import (  # noqa: E402
    ALLOW_DIGESTS,
    ALLOW_ISSUERS,
    APPEND,
    REPLACE,
    REVOKED_DIGESTS,
    REVOKED_ISSUERS,
    ROLE_LEGACY,
    ROLE_OTHER,
    ROLE_RECOVERY,
    DatabaseState,
    EntrySet,
    Image,
    Package,
)
from secure_update.planner import (  # noqa: E402
    NoFeasibleOrderError,
    REASON_DIGEST_REVOKED,
    REASON_NO_TRUSTED_PATH,
    REASON_VALID_SIGNATURE,
    evaluate_bootability,
    find_installation_order,
    render_report,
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


class EndToEndScenarioTests(unittest.TestCase):
    def setUp(self):
        # The legacy image is multi-signed; one issuer is already revoked.
        self.legacy = Image(
            "fw-legacy", ROLE_LEGACY, ("iss-old", "iss-ops")
        )
        self.recovery_a = Image(
            "rec-a", ROLE_RECOVERY, ("iss-rel",)
        )
        self.recovery_b = Image(
            "rec-b", ROLE_RECOVERY, ("iss-rel",)
        )
        self.monitor = Image("fw-mon", ROLE_OTHER, ("iss-ops",))
        self.images = [
            self.legacy,
            self.recovery_a,
            self.recovery_b,
            self.monitor,
        ]
        self.initial = state(
            allow_issuers=["iss-old", "iss-ops", "iss-rel"],
            revoked_issuers=["iss-old"],
        )
        self.packages = [
            Package(
                "p1-anchor-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["rec-a", "rec-b"]),
            ),
            Package(
                "p2-retire-ops",
                REVOKED_ISSUERS,
                APPEND,
                EntrySet(["iss-ops"]),
            ),
            Package(
                "p3-revoke-legacy-digest",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["fw-legacy"]),
                depends_on=("p2-retire-ops",),
            ),
            Package(
                "p4-rotate-issuer-table",
                ALLOW_ISSUERS,
                REPLACE,
                EntrySet(["iss-rel", "iss-new"]),
            ),
            Package(
                "p5-trust-new-monitor",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["fw-mon"]),
            ),
        ]

    def test_full_plan_evidence(self):
        result = find_installation_order(
            self.images, self.packages, self.initial
        )

        # Dependency: digest revocation must follow the ops revocation.
        self.assertLess(
            result.order.index("p2-retire-ops"),
            result.order.index("p3-revoke-legacy-digest"),
        )
        # All packages are installed exactly once.
        self.assertEqual(
            sorted(result.order), sorted(p.package_id for p in self.packages)
        )
        self.assertEqual(len(result.steps), len(self.packages))

        # The recovery invariant holds at every single step.
        for report in result.steps:
            self.assertTrue(report.bootable_recovery_digests)
            for digest in report.bootable_recovery_digests:
                self.assertTrue(
                    report.decision_for(digest).bootable
                )

        # Before the ops issuer is revoked, the legacy image still boots via
        # its remaining valid signature path; afterwards it cannot.
        ops_step = result.order.index("p2-retire-ops")
        before_ops = result.steps[ops_step - 1]
        self.assertTrue(
            before_ops.decision_for("fw-legacy").bootable
        )
        after_ops = result.steps[ops_step]
        legacy_after_ops = after_ops.decision_for("fw-legacy")
        self.assertFalse(legacy_after_ops.bootable)
        self.assertEqual(
            legacy_after_ops.reason, REASON_NO_TRUSTED_PATH
        )
        path_map = {
            path.issuer: path for path in legacy_after_ops.paths
        }
        self.assertFalse(path_map["iss-old"].valid)
        self.assertFalse(path_map["iss-ops"].valid)

        # Isolation first occurs when both signature paths are dead; the
        # later digest revocation keeps it rejected.
        self.assertEqual(result.isolation_step, ops_step + 1)
        digest_step_index = result.order.index(
            "p3-revoke-legacy-digest"
        )
        digest_decision = result.steps[
            digest_step_index
        ].decision_for("fw-legacy")
        self.assertFalse(digest_decision.bootable)
        self.assertEqual(
            digest_decision.reason, REASON_DIGEST_REVOKED
        )
        for report in result.steps[result.isolation_step - 1:]:
            self.assertFalse(report.legacy_bootable)

        # Issuer table rotation drops the legacy issuers but keeps release.
        rotation_index = result.order.index("p4-rotate-issuer-table")
        rotated = result.steps[rotation_index].state
        self.assertEqual(
            rotated.allow_issuers, EntrySet(["iss-rel", "iss-new"])
        )

        # Final library contents.
        self.assertEqual(
            result.final_state.allow_digests,
            EntrySet(["rec-a", "rec-b", "fw-mon"]),
        )
        self.assertEqual(
            result.final_state.allow_issuers,
            EntrySet(["iss-rel", "iss-new"]),
        )
        self.assertEqual(
            result.final_state.revoked_digests,
            EntrySet(["fw-legacy"]),
        )
        self.assertEqual(
            result.final_state.revoked_issuers,
            EntrySet(["iss-old", "iss-ops"]),
        )

    def test_rendered_report_documents_each_database_change(self):
        result = find_installation_order(
            self.images, self.packages, self.initial
        )
        text = render_report(result)
        for package in self.packages:
            self.assertIn(package.package_id, text)
        self.assertIn("Initial databases", text)
        self.assertIn("Final databases", text)
        self.assertIn("signature path issuer=iss-old", text)
        self.assertIn("signature path issuer=iss-ops", text)
        self.assertIn(
            f"Legacy isolation point: step {result.isolation_step}", text
        )

    def test_manual_replay_matches_planner_decisions(self):
        result = find_installation_order(
            self.images, self.packages, self.initial
        )
        by_id = {p.package_id: p for p in self.packages}
        state_snapshot = self.initial
        for report in result.steps:
            state_snapshot = state_snapshot.apply(
                by_id[report.package_id]
            )
            self.assertEqual(state_snapshot, report.state)
            for image in self.images:
                expected = evaluate_bootability(image, state_snapshot)
                actual = report.decision_for(image.digest)
                self.assertEqual(expected.bootable, actual.bootable)
                self.assertEqual(expected.reason, actual.reason)


class InfeasibleEndToEndTests(unittest.TestCase):
    def test_rotation_without_anchor_kills_recovery(self):
        legacy = Image("fw-legacy", ROLE_LEGACY, ("iss-ops",))
        recovery = Image("rec-a", ROLE_RECOVERY, ("iss-rel",))
        initial = state(allow_issuers=["iss-ops", "iss-rel"])
        packages = [
            Package(
                "p-revoke-legacy",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["fw-legacy"]),
            ),
            Package(
                "p-rotate",
                ALLOW_ISSUERS,
                REPLACE,
                EntrySet(["iss-new"]),
            ),
        ]
        with self.assertRaises(NoFeasibleOrderError):
            find_installation_order(
                [legacy, recovery], packages, initial
            )

    def test_valid_signature_reason_appears_in_trace(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery = Image("rec", ROLE_RECOVERY, ("iss-b",))
        initial = state(allow_issuers=["iss-a", "iss-b"])
        packages = [
            Package(
                "p-anchor", ALLOW_DIGESTS, APPEND, EntrySet(["rec"])
            ),
            Package(
                "p-isolate",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy"]),
            ),
        ]
        result = find_installation_order(
            [legacy, recovery], packages, initial
        )
        pre = result.steps[0].decision_for("legacy")
        self.assertTrue(pre.bootable)
        self.assertEqual(pre.reason, REASON_VALID_SIGNATURE)


if __name__ == "__main__":
    unittest.main()
