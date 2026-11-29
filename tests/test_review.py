"""Tests for the offline confidentiality review library.

All data is synthetic and local.  Run with:

    python3 -m unittest discover -s tests -v
"""

import unittest

from confreview import (
    Digest,
    DisclosurePolicy,
    FindingKind,
    ObjectNode,
    Ref,
    review_package,
)


def session_policy(**overrides):
    base = dict(
        public_object_ids=frozenset({"sessA", "sessB"}),
        public_members=frozenset({("Session", "user"), ("Session", "label")}),
        digest_only_members=frozenset({("Credential", "password")}),
    )
    base.update(overrides)
    return DisclosurePolicy(**base)


def two_root_table():
    """Two public roots sharing one restricted node."""
    return {
        "sessA": ObjectNode("Session", {"user": Ref("cred"), "label": "alpha"}),
        "sessB": ObjectNode("Session", {"user": Ref("cred"), "label": "beta"}),
        "cred": ObjectNode("Credential", {"password": "hunter2"}),
    }


class CleanPackageTest(unittest.TestCase):
    def test_fully_public_package_passes(self):
        table = {
            "root": ObjectNode("Report", {"title": "daily", "author": Ref("user1")}),
            "user1": ObjectNode("User", {"name": "ada"}),
        }
        policy = DisclosurePolicy(
            public_object_ids=frozenset({"root"}),
            public_classes=frozenset({"User"}),
            public_members=frozenset(
                {("Report", "title"), ("Report", "author"), ("User", "name")}
            ),
        )
        report = review_package(["root"], table, policy)
        self.assertTrue(report.ok, [f.message for f in report.findings])
        self.assertEqual(report.reachable, frozenset({"root", "user1"}))

    def test_digest_only_member_as_digest_passes(self):
        table = {
            "root": ObjectNode(
                "Report", {"token": Digest("sha256", "ab12" * 16)}
            ),
        }
        policy = DisclosurePolicy(
            public_object_ids=frozenset({"root"}),
            digest_only_members=frozenset({("Report", "token")}),
        )
        report = review_package(["root"], table, policy)
        self.assertTrue(report.ok, [f.message for f in report.findings])


class MissingReferenceTest(unittest.TestCase):
    def test_missing_reference_flagged_with_location(self):
        table = {"root": ObjectNode("Root", {"child": Ref("ghost")})}
        policy = DisclosurePolicy(
            public_object_ids=frozenset({"root"}),
            public_members=frozenset({("Root", "child")}),
        )
        report = review_package(["root"], table, policy)
        missing = report.of_kind(FindingKind.MISSING_REFERENCE)
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].subject, "ghost")
        self.assertEqual(
            missing[0].locations[0].render(), "root[0] -> Root.child"
        )
        self.assertFalse(report.ok)

    def test_missing_root_flagged(self):
        report = review_package(["nope"], {}, DisclosurePolicy())
        missing = report.of_kind(FindingKind.MISSING_REFERENCE)
        self.assertEqual([f.subject for f in missing], ["nope"])


class ExtraneousAttachmentTest(unittest.TestCase):
    def test_unreachable_tail_entry_flagged(self):
        table = {
            "root": ObjectNode("Root", {}),
            "junk": ObjectNode("Leftover", {}),
        }
        policy = DisclosurePolicy(public_classes=frozenset({"Root", "Leftover"}))
        report = review_package(["root"], table, policy)
        extra = report.of_kind(FindingKind.EXTRANEOUS_ATTACHMENT)
        self.assertEqual([f.subject for f in extra], ["junk"])
        self.assertEqual(report.reachable, frozenset({"root"}))


class SharedRestrictedNodeTest(unittest.TestCase):
    """Two public roots share one restricted node (the required scenario)."""

    def test_shared_node_flagged_with_both_source_locations(self):
        report = review_package(["sessA", "sessB"], two_root_table(), session_policy())

        # The restricted object is flagged once, but both access paths are
        # preserved as source locations.
        obj_findings = [
            f
            for f in report.of_kind(FindingKind.INSUFFICIENT_PERMISSION)
            if f.subject == "cred"
        ]
        self.assertEqual(len(obj_findings), 1)
        self.assertEqual(
            {loc.render() for loc in obj_findings[0].locations},
            {"root[0] -> Session.user", "root[1] -> Session.user"},
        )

        # The digest-only password member is embedded in full form; both
        # source positions of the shared object are preserved too.
        member_findings = [
            f
            for f in report.of_kind(FindingKind.INSUFFICIENT_PERMISSION)
            if f.subject == "Credential.password"
        ]
        self.assertEqual(len(member_findings), 1)
        self.assertEqual(len(member_findings[0].locations), 2)

        # Shared reference sites are exposed on the report.
        self.assertIn("cred", report.shared_references)
        self.assertEqual(len(report.reference_sites["cred"]), 2)

    def test_cutting_one_path_still_leaves_violating_attachment(self):
        table = two_root_table()
        # Cut only the first access path.
        table["sessA"].members["user"] = None
        report = review_package(["sessA", "sessB"], table, session_policy())

        # The restricted node is still reachable via the second root, so it
        # is still a violating attached item in the package tail.
        self.assertIn("cred", report.reachable)
        obj_findings = [
            f
            for f in report.of_kind(FindingKind.INSUFFICIENT_PERMISSION)
            if f.subject == "cred"
        ]
        self.assertEqual(len(obj_findings), 1)
        self.assertEqual(
            [loc.render() for loc in obj_findings[0].locations],
            ["root[1] -> Session.user"],
        )
        # And it is not merely "extraneous": it is genuinely reachable.
        self.assertEqual(report.of_kind(FindingKind.EXTRANEOUS_ATTACHMENT), [])

    def test_cutting_both_paths_turns_node_into_extraneous_attachment(self):
        table = two_root_table()
        table["sessA"].members["user"] = None
        table["sessB"].members["user"] = None
        report = review_package(["sessA", "sessB"], table, session_policy())

        self.assertNotIn("cred", report.reachable)
        self.assertEqual(
            [f.subject for f in report.of_kind(FindingKind.INSUFFICIENT_PERMISSION)],
            [],
        )
        extra = report.of_kind(FindingKind.EXTRANEOUS_ATTACHMENT)
        self.assertEqual([f.subject for f in extra], ["cred"])


class DigestShellTest(unittest.TestCase):
    def test_resolvable_digest_shell_is_reviewed_recursively(self):
        table = {
            "root": ObjectNode(
                "Report",
                {
                    "token": Digest(
                        "sha256",
                        "cd34" * 16,
                        class_name="Token",
                        payload={"inner": Ref("secret")},
                    )
                },
            ),
            "secret": ObjectNode("Secret", {"value": "xyz"}),
        }
        policy = DisclosurePolicy(
            public_object_ids=frozenset({"root"}),
            public_members=frozenset({("Token", "inner")}),
            digest_only_members=frozenset({("Report", "token")}),
        )
        report = review_package(["root"], table, policy)

        # The digest form itself is fine, but the recursively resolved
        # payload reaches a restricted object, which must be flagged.
        self.assertIn("secret", report.reachable)
        flagged = [
            f
            for f in report.of_kind(FindingKind.INSUFFICIENT_PERMISSION)
            if f.subject == "secret"
        ]
        self.assertEqual(len(flagged), 1)
        self.assertEqual(
            flagged[0].locations[0].render(),
            "root[0] -> Report.token -> Token.inner",
        )

    def test_digest_payload_with_dangling_ref_reports_missing(self):
        table = {
            "root": ObjectNode(
                "Report",
                {"token": Digest("sha256", "ef56" * 16, payload={"inner": Ref("void")})},
            ),
        }
        policy = DisclosurePolicy(
            public_object_ids=frozenset({"root"}),
            digest_only_members=frozenset({("Report", "token")}),
        )
        report = review_package(["root"], table, policy)
        missing = report.of_kind(FindingKind.MISSING_REFERENCE)
        self.assertEqual([f.subject for f in missing], ["void"])

    def test_digest_only_member_embedded_as_full_ref_flagged(self):
        table = {
            "root": ObjectNode("Report", {"token": Ref("tok")}),
            "tok": ObjectNode("Token", {}),
        }
        policy = DisclosurePolicy(
            public_object_ids=frozenset({"root", "tok"}),
            digest_only_members=frozenset({("Report", "token")}),
        )
        report = review_package(["root"], table, policy)
        flagged = report.of_kind(FindingKind.INSUFFICIENT_PERMISSION)
        self.assertIn("Report.token", {f.subject for f in flagged})


class CycleTest(unittest.TestCase):
    def test_cycle_terminates_and_closure_location_preserved(self):
        table = {
            "a": ObjectNode("Node", {"next": Ref("b")}),
            "b": ObjectNode("Node", {"next": Ref("a")}),
        }
        policy = DisclosurePolicy(
            public_classes=frozenset({"Node"}),
            public_members=frozenset({("Node", "next")}),
        )
        report = review_package(["a"], table, policy)
        self.assertTrue(report.ok, [f.message for f in report.findings])
        self.assertEqual(report.reachable, frozenset({"a", "b"}))

        # The cycle closure back to "a" is recorded with its source location.
        self.assertEqual(len(report.cycle_closures), 1)
        ref_id, loc = report.cycle_closures[0]
        self.assertEqual(ref_id, "a")
        self.assertEqual(loc.render(), "root[0] -> Node.next -> Node.next")

        # "a" is mentioned from the root and from inside the cycle.
        self.assertEqual(len(report.reference_sites["a"]), 2)
        self.assertIn("a", report.shared_references)


class MemberScopeTest(unittest.TestCase):
    def test_member_outside_public_scope_flagged(self):
        table = {"root": ObjectNode("Root", {"note": "internal"})}
        policy = DisclosurePolicy(public_object_ids=frozenset({"root"}))
        report = review_package(["root"], table, policy)
        flagged = report.of_kind(FindingKind.INSUFFICIENT_PERMISSION)
        self.assertEqual({f.subject for f in flagged}, {"Root.note"})
        self.assertEqual(
            flagged[0].locations[0].render(), "root[0] -> Root.note"
        )


if __name__ == "__main__":
    unittest.main()
