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
    REASON_VALID_SIGNATURE,
    REJECT_LEGACY_REACTIVATED,
    REJECT_NO_RECOVERY,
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


def ids(packages):
    return [package.package_id for package in packages]


class BaselineDigestRevocationTests(unittest.TestCase):
    def setUp(self):
        self.legacy = Image("legacy-digest", ROLE_LEGACY, ("iss-a",))
        self.recovery = Image("recovery-digest", ROLE_RECOVERY, ("iss-b",))
        self.images = [self.legacy, self.recovery]
        self.initial = state(allow_issuers=["iss-a", "iss-b"])
        self.packages = [
            Package(
                "p-allow-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery-digest"]),
            ),
            Package(
                "p-revoke-legacy",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy-digest"]),
            ),
        ]

    def test_feasible_order_and_invariants(self):
        result = find_installation_order(
            self.images, self.packages, self.initial
        )
        self.assertEqual(
            result.order, ("p-allow-recovery", "p-revoke-legacy")
        )
        self.assertEqual(result.isolation_step, 2)
        self.assertEqual(len(result.steps), 2)

        for report in result.steps:
            self.assertIn("recovery-digest", report.bootable_recovery_digests)

        first = result.steps[0]
        self.assertTrue(first.decision_for("legacy-digest").bootable)
        second = result.steps[1]
        legacy_decision = second.decision_for("legacy-digest")
        self.assertFalse(legacy_decision.bootable)
        self.assertEqual(
            legacy_decision.reason, REASON_DIGEST_REVOKED
        )

    def test_final_library_contents(self):
        result = find_installation_order(
            self.images, self.packages, self.initial
        )
        self.assertEqual(
            result.final_state.allow_issuers, EntrySet(["iss-a", "iss-b"])
        )
        self.assertEqual(
            result.final_state.allow_digests, EntrySet(["recovery-digest"])
        )
        self.assertEqual(
            result.final_state.revoked_digests,
            EntrySet(["legacy-digest"]),
        )
        self.assertEqual(result.final_state.revoked_issuers, EntrySet())

    def test_report_contains_evidence(self):
        result = find_installation_order(
            self.images, self.packages, self.initial
        )
        text = render_report(result)
        self.assertIn("Step 1", text)
        self.assertIn("Step 2", text)
        self.assertIn("Legacy isolation point: step 2", text)
        self.assertIn("BOOTABLE", text)
        self.assertIn("REJECTED", text)
        self.assertIn("revoked_digests", text)
        self.assertIn("Final databases", text)


class MultiSignatureIssuerRevocationTests(unittest.TestCase):
    def test_issuer_revocation_only_vetoes_its_own_path(self):
        legacy = Image(
            "legacy",
            ROLE_LEGACY,
            ("iss-bad", "iss-good"),
        )
        recovery = Image("recovery", ROLE_RECOVERY, ("iss-rec",))
        initial = state(
            allow_issuers=["iss-bad", "iss-good", "iss-rec"],
        )
        packages = [
            Package(
                "p-allow-rec",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery"]),
            ),
            Package(
                "p-revoke-bad",
                REVOKED_ISSUERS,
                APPEND,
                EntrySet(["iss-bad"]),
            ),
            Package(
                "p-revoke-good",
                REVOKED_ISSUERS,
                APPEND,
                EntrySet(["iss-good"]),
                depends_on=("p-revoke-bad",),
            ),
            Package(
                "p-revoke-legacy-digest",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy"]),
                depends_on=("p-revoke-good",),
            ),
        ]
        result = find_installation_order(
            [legacy, recovery], packages, initial
        )
        self.assertEqual(
            result.order,
            (
                "p-allow-rec",
                "p-revoke-bad",
                "p-revoke-good",
                "p-revoke-legacy-digest",
            ),
        )
        # After the first issuer revocation the legacy image still boots via
        # the surviving signature path.
        after_bad = result.steps[1].decision_for("legacy")
        self.assertTrue(after_bad.bootable)
        self.assertEqual(after_bad.reason, REASON_VALID_SIGNATURE)
        path_map = {path.issuer: path for path in after_bad.paths}
        self.assertFalse(path_map["iss-bad"].valid)
        self.assertTrue(path_map["iss-good"].valid)

        # After both paths die and the digest is revoked the image is gone.
        final_legacy = result.steps[-1].decision_for("legacy")
        self.assertFalse(final_legacy.bootable)
        self.assertEqual(final_legacy.reason, REASON_DIGEST_REVOKED)


class RecoveryInvariantTests(unittest.TestCase):
    def test_wiping_only_recovery_trust_path_is_infeasible(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery = Image("recovery", ROLE_RECOVERY, ("iss-b",))
        initial = state(allow_issuers=["iss-a", "iss-b"])
        packages = [
            Package(
                "p-isolate-legacy",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy"]),
            ),
            Package(
                "p-wipe-recovery-issuer",
                ALLOW_ISSUERS,
                REPLACE,
                EntrySet(["iss-a"]),
            ),
        ]
        with self.assertRaises(NoFeasibleOrderError) as ctx:
            find_installation_order(
                [legacy, recovery], packages, initial
            )
        self.assertTrue(
            any(REJECT_NO_RECOVERY in line for line in ctx.exception.diagnostics)
        )

    def test_second_recovery_keeps_invariant_alive(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery_one = Image("rec1", ROLE_RECOVERY, ("iss-b",))
        recovery_two = Image("rec2", ROLE_RECOVERY, ("iss-c",))
        initial = state(allow_issuers=["iss-a", "iss-b", "iss-c"])
        packages = [
            Package(
                "p-revoke-legacy",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy"]),
            ),
            Package(
                "p-wipe-b",
                ALLOW_ISSUERS,
                REPLACE,
                EntrySet(["iss-a", "iss-c"]),
            ),
        ]
        result = find_installation_order(
            [legacy, recovery_one, recovery_two], packages, initial
        )
        for report in result.steps:
            self.assertIn("rec2", report.bootable_recovery_digests)
        self.assertNotIn(
            "rec1", result.steps[-1].bootable_recovery_digests
        )


class LegacyReactivationTests(unittest.TestCase):
    def _scenario(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery = Image("recovery", ROLE_RECOVERY, ("iss-b",))
        initial = state(allow_issuers=["iss-a", "iss-b"])
        return [legacy, recovery], initial

    def test_planner_backtracks_and_finds_safe_order(self):
        images, initial = self._scenario()
        packages = [
            Package(
                "p-allow-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery"]),
            ),
            Package(
                "p-revoke-legacy",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy"]),
            ),
            Package(
                "p-rewrite-revocations",
                REVOKED_DIGESTS,
                REPLACE,
                EntrySet(["some-other-digest"]),
            ),
        ]
        result = find_installation_order(images, packages, initial)
        # The naive order allow -> revoke -> rewrite would reactivate the
        # legacy image after its isolation point and is therefore pruned.
        # The planner instead performs the rewrite before the isolation.
        self.assertNotEqual(
            result.order,
            (
                "p-allow-recovery",
                "p-revoke-legacy",
                "p-rewrite-revocations",
            ),
        )
        revoke_step = result.order.index("p-revoke-legacy") + 1
        rewrite_step = result.order.index("p-rewrite-revocations") + 1
        self.assertEqual(revoke_step, result.isolation_step)
        self.assertLess(rewrite_step, result.isolation_step)
        for report in result.steps:
            self.assertIn("recovery", report.bootable_recovery_digests)
            if report.step >= result.isolation_step:
                self.assertFalse(report.legacy_bootable)

    def test_dependency_forcing_reactivation_is_infeasible(self):
        images, initial = self._scenario()
        packages = [
            Package(
                "p-allow-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery"]),
            ),
            Package(
                "p-revoke-legacy",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy"]),
            ),
            Package(
                "p-rewrite-revocations",
                REVOKED_DIGESTS,
                REPLACE,
                EntrySet(["some-other-digest"]),
                depends_on=("p-revoke-legacy",),
            ),
        ]
        with self.assertRaises(NoFeasibleOrderError) as ctx:
            find_installation_order(images, packages, initial)
        self.assertTrue(
            any(
                REJECT_LEGACY_REACTIVATED in line
                for line in ctx.exception.diagnostics
            )
        )


class DependencyOrderingTests(unittest.TestCase):
    def test_dependencies_are_respected_and_order_is_deterministic(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery = Image("recovery", ROLE_RECOVERY, ("iss-b",))
        initial = state(allow_issuers=["iss-a", "iss-b"])
        packages = [
            Package(
                "p-revoke-legacy",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy"]),
                depends_on=("p-allow-recovery",),
            ),
            Package(
                "p-allow-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery"]),
            ),
        ]
        first = find_installation_order(
            [legacy, recovery], packages, initial
        )
        second = find_installation_order(
            [legacy, recovery], list(reversed(packages)), initial
        )
        self.assertEqual(
            first.order, ("p-allow-recovery", "p-revoke-legacy")
        )
        self.assertEqual(first.order, second.order)

    def test_dependency_cycle_rejected(self):
        packages = [
            Package(
                "a",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["x"]),
                depends_on=("b",),
            ),
            Package(
                "b",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["y"]),
                depends_on=("a",),
            ),
        ]
        images = [
            Image("legacy", ROLE_LEGACY),
            Image("rec", ROLE_RECOVERY),
        ]
        with self.assertRaises(ValueError):
            find_installation_order(images, packages, state())

    def test_unknown_dependency_rejected(self):
        packages = [
            Package(
                "a",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["x"]),
                depends_on=("missing",),
            ),
        ]
        images = [
            Image("legacy", ROLE_LEGACY),
            Image("rec", ROLE_RECOVERY),
        ]
        with self.assertRaises(ValueError):
            find_installation_order(images, packages, state())


class InitiallyIsolatedTests(unittest.TestCase):
    def test_initial_isolation_has_step_zero_and_stays_rejected(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery = Image("recovery", ROLE_RECOVERY, ("iss-b",))
        initial = state(
            allow_issuers=["iss-a", "iss-b"],
            revoked_digests=["legacy"],
        )
        packages = [
            Package(
                "p-allow-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery"]),
            ),
        ]
        result = find_installation_order(
            [legacy, recovery], packages, initial
        )
        self.assertEqual(result.isolation_step, 0)
        self.assertEqual(result.order, ("p-allow-recovery",))
        self.assertFalse(result.steps[0].legacy_bootable)

    def test_reactivating_initially_isolated_legacy_is_infeasible(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery = Image("recovery", ROLE_RECOVERY, ("iss-b",))
        initial = state(
            allow_issuers=["iss-a", "iss-b"],
            revoked_digests=["legacy"],
        )
        packages = [
            Package(
                "p-allow-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery"]),
            ),
            Package(
                "p-clear-revocations",
                REVOKED_DIGESTS,
                REPLACE,
                EntrySet(),
            ),
        ]
        with self.assertRaises(NoFeasibleOrderError) as ctx:
            find_installation_order(
                [legacy, recovery], packages, initial
            )
        self.assertTrue(
            any(
                REJECT_LEGACY_REACTIVATED in line
                for line in ctx.exception.diagnostics
            )
        )


class NoIsolationPossibleTests(unittest.TestCase):
    def test_legacy_never_rejected_is_infeasible(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery = Image("recovery", ROLE_RECOVERY, ("iss-b",))
        initial = state(allow_issuers=["iss-a", "iss-b"])
        packages = [
            Package(
                "p-allow-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery"]),
            ),
        ]
        with self.assertRaises(NoFeasibleOrderError) as ctx:
            find_installation_order(
                [legacy, recovery], packages, initial
            )
        self.assertTrue(
            any(
                "legacy_still_bootable" in line
                for line in ctx.exception.diagnostics
            )
        )

    def test_no_recovery_image_rejected(self):
        images = [Image("legacy", ROLE_LEGACY, ("iss-a",))]
        packages = [
            Package(
                "p", REVOKED_DIGESTS, APPEND, EntrySet(["legacy"])
            ),
        ]
        with self.assertRaises(ValueError):
            find_installation_order(
                images, packages, state(allow_issuers=["iss-a"])
            )

    def test_duplicate_ids_and_missing_legacy_rejected(self):
        packages = [
            Package("dup", REVOKED_DIGESTS, APPEND, EntrySet(["x"])),
            Package("dup", ALLOW_DIGESTS, APPEND, EntrySet(["y"])),
        ]
        images = [
            Image("legacy", ROLE_LEGACY),
            Image("rec", ROLE_RECOVERY),
        ]
        with self.assertRaises(ValueError):
            find_installation_order(images, packages, state())

        bad_images = [
            Image("a", ROLE_OTHER),
            Image("b", ROLE_RECOVERY),
        ]
        good_packages = [
            Package("p", REVOKED_DIGESTS, APPEND, EntrySet(["a"])),
        ]
        with self.assertRaises(ValueError):
            find_installation_order(bad_images, good_packages, state())


class InterleavedAppendReplaceTests(unittest.TestCase):
    def test_append_then_replace_then_append_across_databases(self):
        legacy = Image("legacy", ROLE_LEGACY, ("iss-a",))
        recovery = Image("recovery", ROLE_RECOVERY, ("iss-b",))
        initial = state(allow_issuers=["iss-a", "iss-b"])
        packages = [
            Package(
                "p1-append-revoked-issuer",
                REVOKED_ISSUERS,
                APPEND,
                EntrySet(["iss-stale"]),
            ),
            Package(
                "p2-replace-revoked-issuer",
                REVOKED_ISSUERS,
                REPLACE,
                EntrySet(["iss-fresh"]),
                depends_on=("p1-append-revoked-issuer",),
            ),
            Package(
                "p3-allow-recovery",
                ALLOW_DIGESTS,
                APPEND,
                EntrySet(["recovery"]),
            ),
            Package(
                "p4-revoke-legacy",
                REVOKED_DIGESTS,
                APPEND,
                EntrySet(["legacy"]),
            ),
        ]
        result = find_installation_order(
            [legacy, recovery], packages, initial
        )
        # p1 -> p2 chain preserved; p3 before p4; deterministic tie-breaking.
        self.assertEqual(result.order.index("p1-append-revoked-issuer"), 0)
        self.assertEqual(result.order.index("p2-replace-revoked-issuer"), 1)
        self.assertEqual(
            result.order,
            (
                "p1-append-revoked-issuer",
                "p2-replace-revoked-issuer",
                "p3-allow-recovery",
                "p4-revoke-legacy",
            ),
        )
        # The replacement wipes the stale entry; only the fresh one remains.
        self.assertEqual(
            result.final_state.revoked_issuers, EntrySet(["iss-fresh"])
        )
        self.assertEqual(
            result.final_state.revoked_digests, EntrySet(["legacy"])
        )
        self.assertEqual(
            result.final_state.allow_digests, EntrySet(["recovery"])
        )
        self.assertEqual(result.isolation_step, 4)


if __name__ == "__main__":
    unittest.main()
