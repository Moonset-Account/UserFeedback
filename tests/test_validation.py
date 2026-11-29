"""输入校验、错误类型与拒绝路径的边界测试。"""

import unittest

from config_center import (
    AddMask,
    ConfigCenter,
    ConfigCenterError,
    CreateGroup,
    DuplicateCreateName,
    DuplicateGroupRename,
    DuplicateLegacyIdentity,
    DuplicateSubscriptionId,
    GroupId,
    GroupNameOccupied,
    Ident,
    InvalidCommitId,
    InvalidGroupName,
    InvalidMaskTarget,
    InvalidNamespaceName,
    InvalidOperation,
    InvalidOverrideTarget,
    InvalidServiceName,
    InvalidSubscriptionId,
    InvalidValueType,
    LegacyIdentityAlreadyExists,
    MaskTarget,
    NewNameAlreadyExists,
    RemoveMask,
    RemoveOverride,
    RenameGroup,
    RenameNameMismatch,
    SetOverride,
    StaleCursor,
    Tier,
    UnknownGroup,
    UnknownSubscription,
    UnresolvedGroupReference,
    normalize_group_name,
    normalize_namespace_name,
    normalize_service_name,
    validate_value,
)


class NameValidationTest(unittest.TestCase):
    def test_accepts_reasonable_names(self):
        for name in ["ns-1", "team_a", "a.b.c", "N1", "服务"]:
            self.assertEqual(normalize_namespace_name(name), name)
            self.assertEqual(normalize_service_name(name), name)
            self.assertEqual(normalize_group_name(name), name)

    def test_rejects_bad_names(self):
        for bad in ["", " lead", "trail ", "in ner", "tab\tname", "x" * 129]:
            for fn in (
                normalize_namespace_name,
                normalize_service_name,
                normalize_group_name,
            ):
                with self.assertRaises(ConfigCenterError):
                    fn(bad)

    def test_rejects_non_strings(self):
        for bad in [None, 1, 1.5, b"x", [], ()]:
            with self.assertRaises(InvalidNamespaceName):
                normalize_namespace_name(bad)
            with self.assertRaises(InvalidServiceName):
                normalize_service_name(bad)
            with self.assertRaises(InvalidGroupName):
                normalize_group_name(bad)

    def test_128_chars_is_allowed(self):
        name = "x" * 128
        self.assertEqual(normalize_namespace_name(name), name)


class ValueValidationTest(unittest.TestCase):
    def test_accepts_supported_types(self):
        for value in ["s", "", 0, -1, 0.0, 1.5, True, False, None]:
            self.assertEqual(validate_value(value), value)

    def test_rejects_unsupported_types(self):
        for bad in [[], {}, set(), object(), b"x", complex(1, 2)]:
            with self.assertRaises(InvalidValueType):
                validate_value(bad)

    def test_rejects_nan(self):
        with self.assertRaises(InvalidValueType):
            validate_value(float("nan"))

    def test_infinity_is_allowed(self):
        self.assertEqual(validate_value(float("inf")), float("inf"))

    def test_set_override_validates_at_construction(self):
        with self.assertRaises(InvalidValueType):
            SetOverride(Ident.global_(), "k", [1])
        with self.assertRaises(InvalidOverrideTarget):
            SetOverride(Ident.global_(), "", 1)
        with self.assertRaises(InvalidOverrideTarget):
            RemoveOverride(Ident.global_(), "")


class IdentValidationTest(unittest.TestCase):
    def test_global_has_no_namespace(self):
        ident = Ident.global_()
        self.assertIs(ident.tier, Tier.GLOBAL)
        self.assertIsNone(ident.namespace)
        self.assertIsNone(ident.service)

    def test_illegal_combinations(self):
        with self.assertRaises(InvalidOverrideTarget):
            Ident("ns", None, Tier.GLOBAL)
        with self.assertRaises(InvalidOverrideTarget):
            Ident(None, None, Tier.NAMESPACE)
        with self.assertRaises(InvalidOverrideTarget):
            Ident("ns", None, Tier.SERVICE)
        with self.assertRaises(InvalidOverrideTarget):
            Ident("ns", "svc", Tier.NAMESPACE)

    def test_ident_str(self):
        self.assertEqual(str(Ident.global_()), "global")
        self.assertEqual(str(Ident.namespace("a")), "namespace:a")
        self.assertEqual(str(Ident.service("a", "b")), "service:a/b")


class MaskTargetValidationTest(unittest.TestCase):
    def test_namespace_mask(self):
        target = MaskTarget.for_namespace("ns")
        self.assertEqual(target.namespace, "ns")
        self.assertIsNone(target.service)
        self.assertEqual(str(target), "mask:ns/*")

    def test_service_mask(self):
        target = MaskTarget.for_service("ns", "svc")
        self.assertEqual(str(target), "mask:ns/svc")

    def test_missing_namespace_is_rejected(self):
        with self.assertRaises(InvalidMaskTarget):
            MaskTarget("")

    def test_add_mask_requires_mask_target(self):
        with self.assertRaises(InvalidMaskTarget):
            AddMask("ns/svc")
        with self.assertRaises(InvalidMaskTarget):
            RemoveMask(None)


class RenameValidationTest(unittest.TestCase):
    def test_same_old_and_new_is_rejected(self):
        with self.assertRaises(ConfigCenterError):
            RenameGroup(GroupId("g1"), "same", "same")

    def test_requires_group_id(self):
        with self.assertRaises(ConfigCenterError):
            RenameGroup("g1", "a", "b")

    def test_unknown_group_identity_is_rejected(self):
        center = ConfigCenter()
        with self.assertRaises(UnknownGroup):
            center.commit("x", [RenameGroup(GroupId("missing"), "a", "b")])


class CommitValidationTest(unittest.TestCase):
    def setUp(self):
        self.center = ConfigCenter()
        self.center.commit("boot", [CreateGroup("a"), CreateGroup("b")])
        self.gid_a = self.center.group_id("a")
        self.gid_b = self.center.group_id("b")

    def test_empty_commit_id(self):
        with self.assertRaises(InvalidCommitId):
            self.center.commit("", [])
        with self.assertRaises(InvalidCommitId):
            self.center.commit(123, [])

    def test_non_iterable_operations(self):
        with self.assertRaises(InvalidOperation):
            self.center.commit("x", 42)

    def test_unknown_operation_object(self):
        with self.assertRaises(InvalidOperation):
            self.center.commit("x", [object()])

    def test_duplicate_create_name(self):
        with self.assertRaises(DuplicateCreateName):
            self.center.commit("x", [CreateGroup("new"), CreateGroup("new")])
        self.assertEqual(self.center.head, 1)  # 只有 setUp 的 boot

    def test_create_existing_name(self):
        with self.assertRaises(GroupNameOccupied):
            self.center.commit("x", [CreateGroup("a")])

    def test_create_using_existing_identity(self):
        with self.assertRaises(LegacyIdentityAlreadyExists):
            self.center.commit("x", [CreateGroup("c", group_id=self.gid_a.raw)])

    def test_create_colliding_with_rename_target(self):
        with self.assertRaises(GroupNameOccupied):
            self.center.commit(
                "x", [RenameGroup(self.gid_a, "a", "z"), CreateGroup("z")]
            )

    def test_rename_to_existing_name(self):
        with self.assertRaises(NewNameAlreadyExists):
            self.center.commit("x", [RenameGroup(self.gid_a, "a", "b")])

    def test_duplicate_rename_of_same_group(self):
        with self.assertRaises(DuplicateLegacyIdentity):
            self.center.commit(
                "x",
                [
                    RenameGroup(self.gid_a, "a", "a1"),
                    RenameGroup(self.gid_a, "a", "a2"),
                ],
            )

    def test_duplicate_rename_target(self):
        with self.assertRaises(DuplicateGroupRename):
            self.center.commit(
                "x",
                [
                    RenameGroup(self.gid_a, "a", "z"),
                    RenameGroup(self.gid_b, "b", "z"),
                ],
            )

    def test_rename_old_name_mismatch(self):
        with self.assertRaises(RenameNameMismatch):
            self.center.commit("x", [RenameGroup(self.gid_a, "b", "z")])

    def test_reference_to_target_path(self):
        with self.assertRaises(UnresolvedGroupReference):
            self.center.commit(
                "x",
                [
                    RenameGroup(self.gid_a, "a", "z"),
                    SetOverride(Ident.namespace("z"), "k", 1),
                ],
            )

    def test_reference_to_unknown_namespace(self):
        with self.assertRaises(UnknownGroup):
            self.center.commit("x", [AddMask(MaskTarget.for_namespace("ghost"))])

    def test_failed_commit_is_atomic(self):
        before = self.center.full_snapshot()
        with self.assertRaises(ConfigCenterError):
            self.center.commit(
                "x",
                [
                    SetOverride(Ident.global_(), "k", 1),
                    RenameGroup(self.gid_a, "a", "b"),
                ],
            )
        after = self.center.full_snapshot()
        self.assertEqual(before.seq, after.seq)
        self.assertEqual(dict(before.globals), dict(after.globals))
        self.assertEqual(
            {str(g): s.name for g, s in before.groups.items()},
            {str(g): s.name for g, s in after.groups.items()},
        )
        self.assertEqual(before.masks, after.masks)

    def test_error_hierarchy(self):
        self.assertTrue(issubclass(ConfigCenterError, ValueError))
        for exc in (
            InvalidCommitId,
            UnknownGroup,
            NewNameAlreadyExists,
            StaleCursor,
            UnknownSubscription,
        ):
            self.assertTrue(issubclass(exc, ConfigCenterError))


class SubscriptionValidationTest(unittest.TestCase):
    def setUp(self):
        self.center = ConfigCenter()
        self.center.commit("boot", [CreateGroup("a")])

    def test_duplicate_subscription_id(self):
        self.center.subscribe("a", "svc", "s1")
        with self.assertRaises(DuplicateSubscriptionId):
            self.center.subscribe("a", "svc", "s1")

    def test_invalid_subscription_id(self):
        with self.assertRaises(InvalidSubscriptionId):
            self.center.subscribe("a", "svc", "")
        with self.assertRaises(InvalidSubscriptionId):
            self.center.subscribe("a", "svc", 5)

    def test_resume_unknown_group(self):
        with self.assertRaises(UnknownGroup):
            self.center.resume(GroupId("nope"), "svc", 0)

    def test_resume_mismatched_subscription_id(self):
        self.center.commit("boot2", [CreateGroup("b")])
        sub = self.center.subscribe("a", "svc", "s1")
        with self.assertRaises(InvalidSubscriptionId):
            self.center.resume(self.center.group_id("b"), "svc", 0, sub.subscription_id)

    def test_resume_out_of_range_cursor(self):
        gid = self.center.group_id("a")
        with self.assertRaises(StaleCursor):
            self.center.resume(gid, "svc", 99)
        with self.assertRaises(StaleCursor):
            self.center.resume(gid, "svc", -1)

    def test_changes_between_rejects_reversed_range(self):
        gid = self.center.group_id("a")
        with self.assertRaises(StaleCursor):
            self.center.changes_between(gid, "svc", 2, 1)

    def test_resume_without_subscription_id_is_stateless(self):
        gid = self.center.group_id("a")
        result = self.center.resume(gid, "svc", self.center.head)
        self.assertEqual(result.changes, ())
        self.assertEqual(dict(result.values), dict(self.center.snapshot(gid, "svc")))


class SnapshotAndGroupLookupTest(unittest.TestCase):
    def test_group_id_lookup_validates_name(self):
        center = ConfigCenter()
        with self.assertRaises(InvalidNamespaceName):
            center.group_id("")
        with self.assertRaises(UnknownGroup):
            center.group_id("ghost")

    def test_resolve_validates_service_name(self):
        center = ConfigCenter()
        center.commit("boot", [CreateGroup("a")])
        with self.assertRaises(InvalidServiceName):
            center.resolve("a", "")

    def test_snapshot_unknown_group(self):
        center = ConfigCenter()
        with self.assertRaises(UnknownGroup):
            center.snapshot(GroupId("x"), "svc")

    def test_snapshot_at_requires_int(self):
        center = ConfigCenter()
        with self.assertRaises(StaleCursor):
            center.full_snapshot("1")
        with self.assertRaises(StaleCursor):
            center.full_snapshot(True)


if __name__ == "__main__":
    unittest.main()
