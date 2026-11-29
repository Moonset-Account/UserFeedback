"""组 / 覆盖 / 屏蔽在多次搬迁与订阅重连下的交错场景。"""

import unittest

from config_center import (
    AddMask,
    ConfigCenter,
    CreateGroup,
    GroupId,
    Ident,
    MaskTarget,
    RemoveMask,
    RemoveOverride,
    RenameGroup,
    SetOverride,
    Tier,
    apply_changes,
)


class InterleavedMigrationTest(unittest.TestCase):
    """题面主场景：一批服务从旧应用组搬到新命名空间，订阅者连续跟随。"""

    def setUp(self):
        self.center = ConfigCenter()
        self.center.commit(
            "bootstrap",
            [CreateGroup("legacy-payments"), CreateGroup("legacy-orders")],
        )
        self.pay = self.center.group_id("legacy-payments")
        self.ord = self.center.group_id("legacy-orders")
        self.center.commit(
            "baseline",
            [
                SetOverride(Ident.global_(), "db.host", "global-db"),
                SetOverride(Ident.global_(), "db.port", 5432),
                SetOverride(Ident.global_(), "feature.flag", False),
                SetOverride(Ident.namespace("legacy-payments"), "db.host", "pay-db"),
                SetOverride(Ident.service("legacy-payments", "ledger"), "db.port", 6000),
                SetOverride(Ident.service("legacy-orders", "cart"), "cart.size", 10),
            ],
        )

    def test_subscriber_follows_two_sequential_moves(self):
        sub = self.center.subscribe("legacy-payments", "ledger", "s-pay")
        cursor = sub.cursor
        baseline = dict(self.center.snapshot(self.pay, "ledger"))

        # 第一跳：搬到 team-payments，数值全部不变，只有提供者变化。
        self.center.commit("move-1", [RenameGroup(self.pay, "legacy-payments", "team-payments")])
        poll1 = self.center.poll("s-pay", cursor=cursor)
        self.assertTrue(poll1.changes)
        self.assertEqual(
            apply_changes(baseline, poll1.changes),
            dict(self.center.resolve("team-payments", "ledger")),
        )

        # 第二跳：再搬到 final-payments，同一提交内还有其它组的搬迁。
        cursor2 = poll1.cursor
        baseline2 = dict(poll1.values)
        self.center.commit(
            "move-2",
            [
                RenameGroup(self.pay, "team-payments", "final-payments"),
                RenameGroup(self.ord, "legacy-orders", "final-orders"),
            ],
        )
        poll2 = self.center.poll("s-pay", cursor=cursor2)
        self.assertEqual(
            apply_changes(baseline2, poll2.changes),
            dict(self.center.resolve("final-payments", "ledger")),
        )
        # 与直接读取的出处一致
        for key, resolved in self.center.resolve("final-payments", "ledger").items():
            self.assertEqual(poll2.values[key], resolved)

    def test_old_cursor_reconnect_after_both_moves(self):
        sub = self.center.subscribe("legacy-payments", "ledger", "s-pay")
        cursor = sub.cursor
        baseline = dict(self.center.snapshot(self.pay, "ledger"))
        self.center.commit("move-1", [RenameGroup(self.pay, "legacy-payments", "team-payments")])
        self.center.commit("move-2", [RenameGroup(self.pay, "team-payments", "final-payments")])
        self.center.commit(
            "tune", [SetOverride(Ident.service("final-payments", "ledger"), "db.port", 6100)]
        )

        # 订阅者离线，只带回旧游标
        result = self.center.poll("s-pay", cursor=cursor)
        self.assertEqual(
            apply_changes(baseline, result.changes),
            dict(self.center.resolve("final-payments", "ledger")),
        )
        self.assertEqual(result.cursor, self.center.head)

    def test_mask_follows_group_during_move(self):
        self.center.commit(
            "mask", [AddMask(MaskTarget.for_service("legacy-payments", "ledger"))]
        )
        self.assertNotIn("db.host", self.center.resolve("legacy-payments", "ledger"))
        self.center.commit("move", [RenameGroup(self.pay, "legacy-payments", "newname")])
        values = self.center.resolve("newname", "ledger")
        self.assertNotIn("db.host", values)  # 命名空间默认仍被屏蔽
        self.assertNotIn("feature.flag", values)
        self.assertEqual(values["db.port"].value, 6000)  # 服务层覆盖保留
        self.assertEqual(
            [str(t) for t in self.center.masks()], ["mask:newname/ledger"]
        )

    def test_remove_override_with_mask_keeps_isolation(self):
        self.center.commit(
            "both",
            [
                AddMask(MaskTarget.for_service("legacy-payments", "ledger")),
                RemoveOverride(Ident.service("legacy-payments", "ledger"), "db.port"),
            ],
        )
        values = self.center.resolve("legacy-payments", "ledger")
        # db.port 的命名空间层没有覆盖、全局层被屏蔽 -> 该 key 消失
        self.assertNotIn("db.port", values)
        self.assertNotIn("db.host", values)

    def test_delete_override_falls_back_after_unmask(self):
        self.center.commit(
            "rm-and-mask",
            [
                AddMask(MaskTarget.for_service("legacy-payments", "ledger")),
                RemoveOverride(Ident.service("legacy-payments", "ledger"), "db.port"),
            ],
        )
        self.assertNotIn("db.port", self.center.resolve("legacy-payments", "ledger"))
        self.center.commit(
            "unmask", [RemoveMask(MaskTarget.for_service("legacy-payments", "ledger"))]
        )
        values = self.center.resolve("legacy-payments", "ledger")
        # 屏蔽解除后回落到全局层
        self.assertEqual(values["db.port"].value, 5432)
        self.assertIs(values["db.port"].tier, Tier.GLOBAL)
        self.assertEqual(values["db.host"].value, "pay-db")

    def test_move_and_write_to_new_path_in_later_commit(self):
        self.center.commit("move", [RenameGroup(self.pay, "legacy-payments", "fresh")])
        self.center.commit(
            "write-new",
            [
                SetOverride(Ident.namespace("fresh"), "db.host", "fresh-db"),
                AddMask(MaskTarget.for_namespace("fresh")),
            ],
        )
        values = self.center.resolve("fresh", "ledger")
        self.assertEqual(values["db.host"].value, "fresh-db")
        self.assertEqual(values["db.port"].value, 6000)  # 服务层
        self.assertNotIn("feature.flag", values)  # 全局被命名空间屏蔽

    def test_move_and_reference_old_identity_then_read_new(self):
        self.center.commit(
            "move-with-edit",
            [
                RenameGroup(self.pay, "legacy-payments", "renamed"),
                SetOverride(Ident.namespace("legacy-payments"), "db.host", "edited"),
                RemoveOverride(Ident.service("legacy-payments", "ledger"), "db.port"),
            ],
        )
        values = self.center.resolve("renamed", "ledger")
        self.assertEqual(values["db.host"].value, "edited")
        self.assertEqual(values["db.port"].value, 5432)  # 回落全局
        with self.assertRaises(Exception):
            self.center.resolve("legacy-payments", "ledger")

    def test_group_identity_survives_and_masks_listing_uses_current_names(self):
        self.center.commit(
            "mask-both",
            [
                AddMask(MaskTarget.for_namespace("legacy-payments")),
                AddMask(MaskTarget.for_service("legacy-orders", "cart")),
            ],
        )
        self.center.commit(
            "moves",
            [
                RenameGroup(self.pay, "legacy-payments", "p2"),
                RenameGroup(self.ord, "legacy-orders", "o2"),
            ],
        )
        # 排序规则：命名空间级屏蔽在前，服务级屏蔽在后，各自再按名字排序。
        self.assertEqual(
            [str(t) for t in self.center.masks()], ["mask:p2/*", "mask:o2/cart"]
        )
        self.assertEqual(self.center.group_id("p2"), self.pay)

    def test_two_groups_swap_names_is_rejected(self):
        before = self.center.head
        with self.assertRaises(Exception):
            self.center.commit(
                "swap",
                [
                    RenameGroup(self.pay, "legacy-payments", "legacy-orders"),
                    RenameGroup(self.ord, "legacy-orders", "legacy-payments"),
                ],
            )
        self.assertEqual(self.center.head, before)

    def test_move_to_name_of_group_created_earlier_same_commit(self):
        # 新建组占用了目标名 -> 拒绝
        with self.assertRaises(Exception):
            self.center.commit(
                "conflict",
                [CreateGroup("brand-new"), RenameGroup(self.pay, "legacy-payments", "brand-new")],
            )

    def test_deltas_include_absent_and_provider_change_together(self):
        sub = self.center.subscribe("legacy-payments", "ledger", "s")
        cursor = sub.cursor
        baseline = dict(self.center.snapshot(self.pay, "ledger"))
        self.center.commit(
            "mixed",
            [
                RenameGroup(self.pay, "legacy-payments", "moved"),
                AddMask(MaskTarget.for_service("legacy-payments", "ledger")),
                SetOverride(Ident.service("legacy-payments", "ledger"), "new.key", 1),
            ],
        )
        result = self.center.poll("s", cursor=cursor)
        self.assertEqual(len(result.changes), 1)
        updates = result.changes[0].updates
        # db.host 原来来自命名空间层，现在被屏蔽 -> 消失
        self.assertIsNone(updates["db.host"])
        # db.port 数值不变，但提供者由 legacy-payments 变为 moved
        self.assertEqual(updates["db.port"].value, 6000)
        self.assertEqual(updates["db.port"].namespace, "moved")
        # 新 key 出现
        self.assertEqual(updates["new.key"].value, 1)
        self.assertEqual(
            apply_changes(baseline, result.changes),
            dict(self.center.resolve("moved", "ledger")),
        )

    def test_subscription_bindings_survive_multiple_moves(self):
        sub = self.center.subscribe("legacy-payments", "ledger", "s")
        self.center.commit("m1", [RenameGroup(self.pay, "legacy-payments", "x1")])
        self.center.commit("m2", [RenameGroup(self.pay, "x1", "x2")])
        self.center.commit("m3", [RenameGroup(self.pay, "x2", "x3")])
        state = self.center.subscription("s")
        self.assertEqual(state.group_id, self.pay)
        self.assertEqual(state.namespace, "x3")
        self.assertEqual(
            dict(state.values), dict(self.center.resolve("x3", "ledger"))
        )


class ProviderChangeOnlyTest(unittest.TestCase):
    def test_identical_value_new_provider_yields_delta(self):
        center = ConfigCenter()
        center.commit("boot", [CreateGroup("ns")])
        gid = center.group_id("ns")
        center.commit(
            "seed",
            [
                SetOverride(Ident.global_(), "k", 7),
                SetOverride(Ident.namespace("ns"), "k", 7),
            ],
        )
        sub = center.subscribe("ns", "svc", "s")
        cursor = sub.cursor
        # 数值相同（7），但提供者从全局层变为命名空间层
        center.commit("ns-layer", [SetOverride(Ident.namespace("ns"), "j", 1)])
        center.commit(
            "svc-layer", [SetOverride(Ident.service("ns", "svc"), "k", 7)]
        )
        result = center.poll("s", cursor=cursor)
        by_seq = {c.seq: c for c in result.changes}
        # 提交 ns-layer 只新增了 j，不影响 k
        self.assertNotIn("k", by_seq[cursor + 1].updates)
        # 服务层提供 k=7，与全局层 7 数值相同但提供者不同
        update = by_seq[cursor + 2].updates["k"]
        self.assertEqual(update.value, 7)
        self.assertIs(update.tier, Tier.SERVICE)
        self.assertEqual(update.service, "svc")

    def test_bool_false_vs_zero_is_a_change(self):
        center = ConfigCenter()
        center.commit("boot", [CreateGroup("ns")])
        center.commit("seed", [SetOverride(Ident.global_(), "k", 0)])
        sub = center.subscribe("ns", "svc", "s")
        cursor = sub.cursor
        center.commit("flip", [SetOverride(Ident.global_(), "k", False)])
        result = center.poll("s", cursor=cursor)
        self.assertEqual(len(result.changes), 1)
        self.assertIs(result.changes[0].updates["k"].value, False)


if __name__ == "__main__":
    unittest.main()
