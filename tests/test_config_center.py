import os
import sys
import unittest

# 让 tests/ 直接运行也能 import 到包；与 README 里的发现命令一致。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from config_center import (  # noqa: E402
    AddMask,
    ConfigCenter,
    CreateGroup,
    GroupId,
    Ident,
    MaskTarget,
    RemoveMask,
    RemoveOverride,
    RenameGroup,
    ResolvedValue,
    SetOverride,
    Tier,
    apply_change,
    apply_changes,
)


class CenterTestCase(unittest.TestCase):
    """构造带两个应用组和三层覆盖的基线配置。"""

    def setUp(self) -> None:
        self.center = ConfigCenter()
        self.center.commit(
            "bootstrap",
            [CreateGroup("legacy-a"), CreateGroup("legacy-b")],
        )
        self.gid_a = self.center.group_id("legacy-a")
        self.gid_b = self.center.group_id("legacy-b")
        self.center.commit(
            "seed",
            [
                SetOverride(Ident.global_(), "timeout", 30),
                SetOverride(Ident.global_(), "retries", 3),
                SetOverride(Ident.global_(), "shared", "g"),
                SetOverride(Ident.namespace("legacy-a"), "timeout", 20),
                SetOverride(Ident.namespace("legacy-a"), "shared", "ns-a"),
                SetOverride(Ident.service("legacy-a", "orders"), "timeout", 10),
                SetOverride(Ident.service("legacy-a", "orders"), "mode", "a"),
                SetOverride(Ident.service("legacy-b", "orders"), "mode", "b"),
            ],
        )

    def rename_a(self, new_name: str = "team-a"):
        return RenameGroup(self.gid_a, "legacy-a", new_name)


def value_key(resolved: ResolvedValue):
    """把 ResolvedValue 压成可断言的三元组。"""
    return (resolved.value, resolved.tier, resolved.namespace, resolved.service)


class LayeringTest(CenterTestCase):
    def test_service_beats_namespace_beats_global(self):
        values = self.center.resolve("legacy-a", "orders")
        self.assertEqual(values["timeout"].value, 10)
        self.assertIs(values["timeout"].tier, Tier.SERVICE)
        self.assertEqual(values["timeout"].provider, Ident.service("legacy-a", "orders"))

    def test_namespace_layer_supplies_unoverridden_key(self):
        values = self.center.resolve("legacy-a", "orders")
        self.assertEqual(values["shared"].value, "ns-a")
        self.assertIs(values["shared"].tier, Tier.NAMESPACE)
        self.assertIsNone(values["shared"].service)

    def test_global_layer_is_lowest(self):
        values = self.center.resolve("legacy-a", "orders")
        self.assertEqual(values["retries"].value, 3)
        self.assertIs(values["retries"].tier, Tier.GLOBAL)
        self.assertIsNone(values["retries"].provider.namespace)

    def test_service_without_own_overrides_inherits(self):
        values = self.center.resolve("legacy-a", "payments")
        self.assertEqual(values["timeout"].value, 20)  # 命名空间层
        self.assertIs(values["timeout"].tier, Tier.NAMESPACE)
        self.assertEqual(values["retries"].value, 3)

    def test_resolve_is_sorted_by_key(self):
        self.assertEqual(
            list(self.center.resolve("legacy-a", "orders")),
            ["mode", "retries", "shared", "timeout"],
        )

    def test_global_snapshot(self):
        globals_ = self.center.resolve_global()
        self.assertEqual(set(globals_), {"shared", "retries", "timeout"})
        self.assertTrue(all(v.tier is Tier.GLOBAL for v in globals_.values()))

    def test_value_types_round_trip(self):
        self.center.commit(
            "types",
            [
                SetOverride(Ident.global_(), "i", 1),
                SetOverride(Ident.global_(), "f", 1.5),
                SetOverride(Ident.global_(), "b", True),
                SetOverride(Ident.global_(), "s", "x"),
                SetOverride(Ident.global_(), "n", None),
            ],
        )
        got = self.center.resolve_global()
        expected = {"b": True, "f": 1.5, "i": 1, "n": None, "s": "x"}
        self.assertEqual({k: got[k].value for k in expected}, expected)
        self.assertIs(type(self.center.get("legacy-a", "svc", "b").value), bool)


class ProviderAttributionTest(CenterTestCase):
    def test_equal_value_different_tier_is_not_equal(self):
        lower = ResolvedValue("k", 1, Tier.GLOBAL)
        upper = ResolvedValue("k", 1, Tier.SERVICE, "ns", "svc")
        self.assertFalse(lower == upper)
        self.assertTrue(lower.is_same_value(upper))

    def test_bool_and_int_are_distinct(self):
        self.assertNotEqual(
            ResolvedValue("k", True, Tier.GLOBAL),
            ResolvedValue("k", 1, Tier.GLOBAL),
        )

    def test_provider_tracks_namespace_and_service(self):
        resolved = self.center.get("legacy-a", "orders", "shared")
        self.assertIs(resolved.tier, Tier.NAMESPACE)
        self.assertEqual(resolved.namespace, "legacy-a")
        self.assertIsNone(resolved.service)


class RemoveOverrideTest(CenterTestCase):
    def test_remove_service_override_falls_back_to_namespace(self):
        self.center.commit(
            "rm", [RemoveOverride(Ident.service("legacy-a", "orders"), "timeout")]
        )
        resolved = self.center.get("legacy-a", "orders", "timeout")
        self.assertEqual(resolved.value, 20)
        self.assertIs(resolved.tier, Tier.NAMESPACE)

    def test_remove_namespace_override_falls_back_to_global(self):
        self.center.commit(
            "rm", [RemoveOverride(Ident.namespace("legacy-a"), "shared")]
        )
        resolved = self.center.get("legacy-a", "orders", "shared")
        self.assertEqual(resolved.value, "g")
        self.assertIs(resolved.tier, Tier.GLOBAL)

    def test_remove_last_layer_makes_key_absent(self):
        self.center.commit("g", [SetOverride(Ident.global_(), "temp", 1)])
        self.assertIsNotNone(self.center.get("legacy-a", "orders", "temp"))
        self.center.commit("rm", [RemoveOverride(Ident.global_(), "temp")])
        self.assertIsNone(self.center.get("legacy-a", "orders", "temp"))

    def test_remove_missing_override_is_noop(self):
        before = self.center.head
        self.center.commit(
            "rm", [RemoveOverride(Ident.namespace("legacy-b"), "nope")]
        )
        self.assertEqual(self.center.head, before + 1)
        self.assertEqual(self.center.resolve("legacy-b", "orders"), {
            "mode": ResolvedValue("mode", "b", Tier.SERVICE, "legacy-b", "orders"),
            "retries": ResolvedValue("retries", 3, Tier.GLOBAL),
            "shared": ResolvedValue("shared", "g", Tier.GLOBAL),
            "timeout": ResolvedValue("timeout", 30, Tier.GLOBAL),
        })


class MaskTest(CenterTestCase):
    def test_service_mask_hides_namespace_and_global_defaults(self):
        self.center.commit(
            "mask", [AddMask(MaskTarget.for_service("legacy-a", "orders"))]
        )
        values = self.center.resolve("legacy-a", "orders")
        # 服务层显式覆盖仍然可见。
        self.assertEqual(values["timeout"].value, 10)
        # 命名空间层与全局层被隔离。
        self.assertNotIn("shared", values)
        self.assertNotIn("retries", values)

    def test_mask_does_not_affect_other_services(self):
        self.center.commit(
            "mask", [AddMask(MaskTarget.for_service("legacy-a", "orders"))]
        )
        other = self.center.resolve("legacy-a", "payments")
        self.assertEqual(other["shared"].value, "ns-a")
        self.assertEqual(other["retries"].value, 3)

    def test_namespace_mask_hides_global_for_all_services(self):
        self.center.commit(
            "mask", [AddMask(MaskTarget.for_namespace("legacy-a"))]
        )
        orders = self.center.resolve("legacy-a", "orders")
        self.assertNotIn("retries", orders)
        self.assertEqual(orders["shared"].value, "ns-a")  # 本层覆盖保留
        self.assertEqual(orders["timeout"].value, 10)

    def test_remove_mask_restores_defaults(self):
        target = MaskTarget.for_service("legacy-a", "orders")
        self.center.commit("mask", [AddMask(target)])
        self.assertNotIn("retries", self.center.resolve("legacy-a", "orders"))
        self.center.commit("unmask", [RemoveMask(target)])
        self.assertEqual(
            self.center.get("legacy-a", "orders", "retries").value, 3
        )

    def test_remove_override_with_mask_stays_isolated(self):
        """删除服务覆盖可以回落；但屏蔽标记继续隔离默认值。"""
        self.center.commit(
            "both",
            [
                AddMask(MaskTarget.for_service("legacy-a", "orders")),
                RemoveOverride(Ident.service("legacy-a", "orders"), "timeout"),
            ],
        )
        values = self.center.resolve("legacy-a", "orders")
        # 服务覆盖已删；命名空间与全局都被屏蔽 —— timeout 应彻底消失。
        self.assertNotIn("timeout", values)

    def test_remove_override_without_mask_falls_back(self):
        self.center.commit(
            "rm", [RemoveOverride(Ident.service("legacy-a", "orders"), "timeout")]
        )
        self.assertEqual(
            self.center.get("legacy-a", "orders", "timeout").value, 20
        )

    def test_adding_mask_twice_is_idempotent(self):
        target = MaskTarget.for_service("legacy-a", "orders")
        self.center.commit("m1", [AddMask(target)])
        self.center.commit("m2", [AddMask(target)])
        self.assertEqual(
            [str(t) for t in self.center.masks()], ["mask:legacy-a/orders"]
        )

    def test_masks_listing(self):
        self.center.commit(
            "masks",
            [
                AddMask(MaskTarget.for_service("legacy-b", "orders")),
                AddMask(MaskTarget.for_namespace("legacy-a")),
            ],
        )
        self.assertEqual(
            [str(t) for t in self.center.masks()],
            ["mask:legacy-a/*", "mask:legacy-b/orders"],
        )


class RenameTest(CenterTestCase):
    def test_rename_moves_group_and_its_overrides(self):
        self.center.commit("move", [self.rename_a()])
        self.assertEqual(self.center.group_id("team-a"), self.gid_a)
        with self.assertRaises(Exception):
            self.center.group_id("legacy-a")
        values = self.center.resolve("team-a", "orders")
        self.assertEqual(values["timeout"].value, 10)
        self.assertIs(values["timeout"].tier, Tier.SERVICE)
        self.assertEqual(values["timeout"].namespace, "team-a")

    def test_rename_keeps_other_groups_untouched(self):
        self.center.commit("move", [self.rename_a()])
        self.assertEqual(self.center.group_id("legacy-b"), self.gid_b)
        self.assertEqual(
            self.center.get("legacy-b", "orders", "mode").value, "b"
        )

    def test_path_reference_in_same_commit_uses_original_identity(self):
        self.center.commit(
            "move",
            [
                self.rename_a(),
                SetOverride(Ident.service("legacy-a", "orders"), "mode", "a2"),
                AddMask(MaskTarget.for_service("legacy-a", "orders")),
            ],
        )
        self.assertEqual(self.center.get("team-a", "orders", "mode").value, "a2")
        self.assertNotIn("retries", self.center.resolve("team-a", "orders"))
        self.assertEqual(
            [str(t) for t in self.center.masks()], ["mask:team-a/orders"]
        )

    def test_two_moves_in_one_commit(self):
        self.center.commit(
            "move",
            [
                self.rename_a("team-a"),
                RenameGroup(self.gid_b, "legacy-b", "team-b"),
                SetOverride(Ident.service("legacy-b", "orders"), "mode", "b2"),
            ],
        )
        self.assertEqual(self.center.group_id("team-a"), self.gid_a)
        self.assertEqual(self.center.group_id("team-b"), self.gid_b)
        self.assertEqual(self.center.get("team-b", "orders", "mode").value, "b2")

    def test_rename_to_preexisting_name_is_rejected(self):
        before = self.center.head
        with self.assertRaises(Exception) as ctx:
            self.center.commit("bad", [self.rename_a("legacy-b")])
        self.assertIn("已有组", str(ctx.exception))
        self.assertEqual(self.center.head, before)
        self.assertEqual(self.center.group_id("legacy-a"), self.gid_a)

    def test_swap_in_one_commit_is_rejected(self):
        """a->b 与 b->a 的目标在提交前都被占用，应拒绝。"""
        before = self.center.head
        with self.assertRaises(Exception):
            self.center.commit(
                "swap",
                [
                    RenameGroup(self.gid_a, "legacy-a", "legacy-b"),
                    RenameGroup(self.gid_b, "legacy-b", "legacy-a"),
                ],
            )
        self.assertEqual(self.center.head, before)
        self.assertEqual(self.center.group_id("legacy-a"), self.gid_a)
        self.assertEqual(self.center.group_id("legacy-b"), self.gid_b)

    def test_rename_to_name_vacated_in_same_commit_is_rejected(self):
        """声明：目标名在提交开始时被占用即拒绝，即使占用者本提交迁走。"""
        self.center.commit("add", [CreateGroup("free")])
        before = self.center.head
        with self.assertRaises(Exception):
            self.center.commit(
                "chain",
                [
                    RenameGroup(self.gid_b, "legacy-b", "free"),
                    self.rename_a("legacy-b"),
                ],
            )
        self.assertEqual(self.center.head, before)

    def test_duplicate_rename_same_group_is_rejected(self):
        with self.assertRaises(Exception):
            self.center.commit(
                "dup",
                [self.rename_a("team-a"), self.rename_a("team-b")],
            )

    def test_duplicate_target_is_rejected(self):
        with self.assertRaises(Exception):
            self.center.commit(
                "dup",
                [
                    self.rename_a("same"),
                    RenameGroup(self.gid_b, "legacy-b", "same"),
                ],
            )

    def test_rename_old_name_mismatch_is_rejected(self):
        with self.assertRaises(Exception):
            self.center.commit(
                "bad",
                [RenameGroup(self.gid_a, "legacy-b", "team-a")],
            )

    def test_reference_to_target_path_in_same_commit_is_rejected(self):
        with self.assertRaises(Exception) as ctx:
            self.center.commit(
                "bad",
                [
                    self.rename_a("team-a"),
                    SetOverride(Ident.service("team-a", "orders"), "mode", "x"),
                ],
            )
        self.assertIn("原组身份", str(ctx.exception))

    def test_reference_to_missing_group_is_rejected(self):
        with self.assertRaises(Exception):
            self.center.commit(
                "bad", [SetOverride(Ident.namespace("ghost"), "k", 1)]
            )

    def test_rename_is_idempotent_against_subscriptions(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        self.center.commit("move", [self.rename_a()])
        # 订阅报告当前名字已更新，但仍绑定同一组身份。
        self.assertEqual(self.center.subscription("s1").namespace, "team-a")
        self.assertEqual(self.center.subscription("s1").group_id, self.gid_a)


class AtomicityTest(CenterTestCase):
    def test_failed_commit_changes_nothing(self):
        before_head = self.center.head
        before_state = self.center.full_snapshot()
        with self.assertRaises(Exception):
            self.center.commit(
                "bad",
                [
                    SetOverride(Ident.global_(), "timeout", 99),
                    self.rename_a("legacy-b"),  # 冲突
                ],
            )
        self.assertEqual(self.center.head, before_head)
        self.assertEqual(self.center.get("legacy-a", "orders", "timeout").value, 10)
        after = self.center.full_snapshot()
        self.assertEqual(before_state.seq, after.seq)
        self.assertEqual(
            {str(k): v.name for k, v in before_state.groups.items()},
            {str(k): v.name for k, v in after.groups.items()},
        )

    def test_invalid_commit_id_is_rejected(self):
        with self.assertRaises(Exception):
            self.center.commit("", [])
        with self.assertRaises(Exception):
            self.center.commit(None, [])

    def test_unknown_operation_is_rejected(self):
        with self.assertRaises(Exception):
            self.center.commit("bad", ["not-an-op"])

    def test_history_seq_is_monotonic(self):
        seqs = [seq for seq, _ in self.center.history()]
        self.assertEqual(seqs, [0, 1, 2])
        self.assertEqual(self.center.history()[1][1], "bootstrap")

    def test_snapshot_reads_are_isolated_copies(self):
        """读取接口返回可变副本，改它不影响内部历史。"""
        snap = self.center.snapshot_at(2, self.gid_a, "orders")
        snap["timeout"] = ResolvedValue("timeout", -1, Tier.GLOBAL)
        self.assertEqual(self.center.get("legacy-a", "orders", "timeout").value, 10)

    def test_full_snapshot_mappings_are_read_only(self):
        snap = self.center.full_snapshot()
        with self.assertRaises(TypeError):
            snap.services[("legacy-a", "orders")]["mode"] = None
        with self.assertRaises(TypeError):
            snap.globals["x"] = None
        with self.assertRaises(TypeError):
            snap.groups[self.gid_a] = None


class SnapshotApiTest(CenterTestCase):
    def test_snapshot_by_group_id_survives_rename(self):
        self.center.commit("move", [self.rename_a()])
        snap = self.center.snapshot(self.gid_a, "orders")
        self.assertEqual(snap["timeout"].namespace, "team-a")
        self.assertEqual(snap["timeout"].value, 10)

    def test_snapshot_at_reads_history(self):
        self.center.commit("move", [self.rename_a()])
        old = self.center.snapshot_at(2, self.gid_a, "orders")
        self.assertEqual(old["timeout"].namespace, "legacy-a")
        new = self.center.snapshot_at(3, self.gid_a, "orders")
        self.assertEqual(new["timeout"].namespace, "team-a")

    def test_full_snapshot_shape(self):
        snap = self.center.full_snapshot()
        self.assertEqual(snap.seq, self.center.head)
        self.assertEqual(set(snap.namespaces), {"legacy-a", "legacy-b"})
        self.assertIn(("legacy-a", "orders"), snap.services)
        self.assertEqual(snap.service("legacy-a", "nope"), self.center.resolve("legacy-a", "nope"))

    def test_snapshot_service_matches_resolve_with_masks(self):
        self.center.commit(
            "mask", [AddMask(MaskTarget.for_service("legacy-a", "orders"))]
        )
        snap = self.center.full_snapshot()
        for namespace in ("legacy-a", "legacy-b"):
            for service in ("orders", "payments", "never-seen"):
                self.assertEqual(
                    dict(snap.service(namespace, service)),
                    dict(self.center.resolve(namespace, service)),
                    f"{namespace}/{service}",
                )
        self.assertEqual(dict(snap.service("ghost", "svc")), {})

    def test_out_of_range_seq(self):
        with self.assertRaises(Exception):
            self.center.full_snapshot(self.center.head + 1)
        with self.assertRaises(Exception):
            self.center.full_snapshot(-1)


class SubscriptionReplayTest(CenterTestCase):
    def test_poll_replays_delta_from_old_cursor(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        cursor = sub.cursor
        baseline = self.center.snapshot_at(cursor, self.gid_a, "orders")

        self.center.commit(
            "move",
            [
                self.rename_a(),
                SetOverride(Ident.service("legacy-a", "orders"), "mode", "a2"),
            ],
        )
        result = self.center.poll("s1", cursor=cursor)
        replayed = apply_changes(baseline, result.changes)
        self.assertEqual(replayed, self.center.resolve("team-a", "orders"))
        self.assertEqual(dict(result.values), self.center.resolve("team-a", "orders"))

    def test_rename_with_identical_values_still_reports_provider_change(self):
        """数值未变、提供者变了，差量必须包含该 key。"""
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        cursor = sub.cursor
        self.center.commit("move", [self.rename_a("team-a")])

        result = self.center.poll("s1", cursor=cursor)
        self.assertEqual(len(result.changes), 1)
        updates = result.changes[0].updates
        # 全部生效值的 namespace 都变了（服务 / 命名空间层）。
        self.assertIn("timeout", updates)
        self.assertEqual(updates["timeout"].value, 10)
        self.assertEqual(updates["timeout"].namespace, "team-a")
        self.assertIn("shared", updates)
        self.assertEqual(updates["shared"].value, "ns-a")
        # 全局层提供者不变，不应出现在差量里。
        self.assertNotIn("retries", updates)

    def test_comparing_each_delta_matches_snapshot_progression(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        cursor = sub.cursor
        self.center.commit(
            "c3", [SetOverride(Ident.namespace("legacy-a"), "timeout", 21)]
        )
        self.center.commit("c4", [self.rename_a()])
        self.center.commit(
            "c5",
            [
                AddMask(MaskTarget.for_service("team-a", "orders")),
                RemoveOverride(Ident.service("team-a", "orders"), "mode"),
            ],
        )

        result = self.center.poll("s1", cursor=cursor)
        running = dict(self.center.snapshot_at(cursor, self.gid_a, "orders"))
        for change in result.changes:
            running = apply_change(running, change)
            direct = self.center.snapshot_at(change.seq, self.gid_a, "orders")
            self.assertEqual(running, direct)
        self.assertEqual(running, self.center.resolve("team-a", "orders"))
        self.assertEqual(dict(result.values), running)

    def test_absent_key_is_reported_as_none(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        cursor = sub.cursor
        self.center.commit(
            "mask", [AddMask(MaskTarget.for_service("legacy-a", "orders"))]
        )
        result = self.center.poll("s1", cursor=cursor)
        updates = result.changes[0].updates
        self.assertIn("retries", updates)
        self.assertIsNone(updates["retries"])
        self.assertNotIn("retries", result.values)

    def test_no_changes_commit_produces_empty_poll(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        cursor = sub.cursor
        self.center.commit(
            "other", [SetOverride(Ident.service("legacy-b", "orders"), "mode", "b3")]
        )
        result = self.center.poll("s1", cursor=cursor)
        self.assertEqual(result.changes, ())
        self.assertTrue(result.is_empty)
        self.assertEqual(result.cursor, self.center.head)

    def test_poll_returns_ascending_seq(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        cursor = sub.cursor
        self.center.commit("x1", [SetOverride(Ident.global_(), "retries", 4)])
        self.center.commit("x2", [SetOverride(Ident.global_(), "retries", 5)])
        self.center.commit(
            "x3", [SetOverride(Ident.service("legacy-b", "orders"), "mode", "b4")]
        )
        self.center.commit("x4", [SetOverride(Ident.global_(), "retries", 6)])
        result = self.center.poll("s1", cursor=cursor)
        self.assertEqual([c.seq for c in result.changes], [cursor + 1, cursor + 2, cursor + 4])
        self.assertEqual(
            [c.commit_id for c in result.changes], ["x1", "x2", "x4"]
        )
        self.assertEqual(result.cursor, self.center.head)

    def test_poll_cursor_defaults_to_saved_cursor(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        self.center.commit("x", [SetOverride(Ident.global_(), "retries", 9)])
        first = self.center.poll("s1")
        self.assertEqual(first.cursor, self.center.head)
        self.assertEqual(len(first.changes), 1)
        second = self.center.poll("s1")
        self.assertEqual(second.changes, ())

    def test_reconnect_with_stale_cursor_after_multiple_commits(self):
        """订阅者离线多个提交，用旧游标重连一次补齐。"""
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        cursor = sub.cursor
        baseline = dict(self.center.snapshot_at(cursor, self.gid_a, "orders"))
        for i in range(5):
            self.center.commit(
                f"c{i}",
                [SetOverride(Ident.global_(), "retries", 3 + i)],
            )
        self.center.commit("move", [self.rename_a()])
        result = self.center.poll("s1", cursor=cursor)
        self.assertEqual(
            apply_changes(baseline, result.changes),
            dict(self.center.resolve("team-a", "orders")),
        )
        # 前 5 个提交里只有 4 个真正改了值（retries 3 与基线相同，不产生差量），
        # 加改名共 5 条差量。
        self.assertEqual(len(result.changes), 5)

    def test_subscribe_unknown_group(self):
        with self.assertRaises(Exception):
            self.center.subscribe("ghost", "svc")

    def test_unknown_subscription_id(self):
        with self.assertRaises(Exception):
            self.center.poll("nope", cursor=0)

    def test_out_of_range_cursor(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        with self.assertRaises(Exception):
            self.center.poll("s1", cursor=self.center.head + 5)
        with self.assertRaises(Exception):
            self.center.poll("s1", cursor=-1)

    def test_subscription_values_match_direct_read(self):
        sub = self.center.subscribe("legacy-a", "orders", "s1")
        self.assertEqual(dict(sub.values), dict(self.center.resolve("legacy-a", "orders")))


class MultiMoveReplayTest(unittest.TestCase):
    def test_multi_move_delta_matches_direct(self):
        center = ConfigCenter()
        center.commit(
            "boot", [CreateGroup("a"), CreateGroup("b"), CreateGroup("c")]
        )
        gids = {n: center.group_id(n) for n in ("a", "b", "c")}
        center.commit(
            "seed",
            [
                SetOverride(Ident.global_(), "g", 1),
                SetOverride(Ident.service("a", "svc"), "k", "A"),
                SetOverride(Ident.service("b", "svc"), "k", "B"),
                SetOverride(Ident.service("c", "svc"), "k", "C"),
            ],
        )
        sub_a = center.subscribe("a", "svc", "sa")
        sub_b = center.subscribe("b", "svc", "sb")
        cur = center.head
        base_a = dict(center.snapshot_at(cur, gids["a"], "svc"))
        base_b = dict(center.snapshot_at(cur, gids["b"], "svc"))

        center.commit(
            "migrate",
            [
                RenameGroup(gids["a"], "a", "a2"),
                RenameGroup(gids["b"], "b", "b2"),
                RenameGroup(gids["c"], "c", "c2"),
                SetOverride(Ident.service("b", "svc"), "k", "B2"),
            ],
        )
        ra = center.poll("sa", cursor=cur)
        rb = center.poll("sb", cursor=cur)
        self.assertEqual(
            apply_changes(base_a, ra.changes),
            dict(center.resolve("a2", "svc")),
        )
        self.assertEqual(
            apply_changes(base_b, rb.changes),
            dict(center.resolve("b2", "svc")),
        )
        self.assertEqual(center.resolve("a2", "svc")["k"].value, "A")
        self.assertEqual(center.resolve("b2", "svc")["k"].value, "B2")
        self.assertEqual(center.resolve("c2", "svc")["k"].value, "C")


if __name__ == "__main__":
    unittest.main()
