"""随机化不变式验证（独立参考模型 + 固定种子，可重复）。

参考模型不调用被测引擎的解析 / 回放代码，而是逐条重放同一批操作，
自行按三层优先级与屏蔽规则计算期望值，再与引擎的直接读取逐 key 对照；
同时校验 ``apply_changes(游标处快照, poll.changes) == 直接读取``。
"""

import random
import unittest

from config_center import (
    AddMask,
    ConfigCenter,
    CreateGroup,
    Ident,
    MaskTarget,
    RemoveMask,
    RemoveOverride,
    RenameGroup,
    SetOverride,
    Tier,
    apply_changes,
)

KEYS = ["alpha", "beta", "gamma"]
SERVICES = ["svc1", "svc2"]


class Model:
    """独立的参考模型（仅表达题面语义，不复用引擎代码）。"""

    def __init__(self):
        self.groups = {}          # GroupId -> 当前名字
        self.global_ = {}         # key -> value
        self.ns = {}              # GroupId -> {key: value}
        self.svc = {}             # (GroupId, service) -> {key: value}
        self.masks = set()        # {(GroupId, service|None)}

    def apply(self, ops):
        pre = {name: gid for gid, name in self.groups.items()}
        groups = dict(self.groups)

        renames = [o for o in ops if isinstance(o, RenameGroup)]
        creates = [o for o in ops if isinstance(o, CreateGroup)]
        rest = [o for o in ops if not isinstance(o, (RenameGroup, CreateGroup))]

        targets = set()
        for op in renames:
            assert op.group in groups
            assert groups[op.group] == op.old
            assert op.new not in pre, "target occupied before commit"
            assert op.new not in targets
            targets.add(op.new)

        created = {}
        for op in creates:
            assert op.name not in pre
            assert op.name not in targets
            assert op.name not in created
            gid = op.group_id
            created[op.name] = gid

        for name, gid in created.items():
            groups[gid] = name
        for op in renames:
            groups[op.group] = op.new

        def ref(name):
            if name in pre:
                return pre[name]
            return created[name]

        global_ = dict(self.global_)
        ns = {gid: dict(v) for gid, v in self.ns.items()}
        svc = {k: dict(v) for k, v in self.svc.items()}
        masks = set(self.masks)

        for op in rest:
            if isinstance(op, SetOverride):
                if op.ident.tier is Tier.GLOBAL:
                    global_[op.key] = op.value
                elif op.ident.tier is Tier.NAMESPACE:
                    ns.setdefault(ref(op.ident.namespace), {})[op.key] = op.value
                else:
                    key = (ref(op.ident.namespace), op.ident.service)
                    svc.setdefault(key, {})[op.key] = op.value
            elif isinstance(op, RemoveOverride):
                if op.ident.tier is Tier.GLOBAL:
                    global_.pop(op.key, None)
                elif op.ident.tier is Tier.NAMESPACE:
                    ns.get(ref(op.ident.namespace), {}).pop(op.key, None)
                else:
                    svc.get((ref(op.ident.namespace), op.ident.service), {}).pop(
                        op.key, None
                    )
            elif isinstance(op, AddMask):
                masks.add((ref(op.target.namespace), op.target.service))
            elif isinstance(op, RemoveMask):
                masks.discard((ref(op.target.namespace), op.target.service))

        self.groups = groups
        self.global_ = global_
        self.ns = ns
        self.svc = svc
        self.masks = masks

    def resolve(self, gid, service):
        name = self.groups[gid]
        svc_masked = (gid, service) in self.masks
        ns_masked = (gid, None) in self.masks
        svc_layer = self.svc.get((gid, service), {})
        ns_layer = self.ns.get(gid, {})
        out = {}
        for key in set(self.global_) | set(ns_layer) | set(svc_layer):
            if key in svc_layer:
                out[key] = (svc_layer[key], Tier.SERVICE, name, service)
            elif key in ns_layer and not svc_masked:
                out[key] = (ns_layer[key], Tier.NAMESPACE, name, None)
            elif key in self.global_ and not svc_masked and not ns_masked:
                out[key] = (self.global_[key], Tier.GLOBAL, None, None)
        return out


def as_tuples(values):
    return {k: (v.value, v.tier, v.namespace, v.service) for k, v in values.items()}


class RandomizedInvariantTest(unittest.TestCase):
    def _build_ops(self, rng, model, free_names):
        """生成一批合法操作，并同步更新模型。"""
        ops = []
        gid_to_name = dict(model.groups)

        if rng.random() < 0.4 and len(model.groups) >= 2:
            count = rng.choice([1, 1, 2])
            movable = rng.sample(
                sorted(gid_to_name, key=lambda g: g.raw),
                min(count, len(gid_to_name)),
            )
            planned = []
            taken = set(free_names)
            for gid in movable:
                new = rng.choice(sorted(taken))
                taken.discard(new)
                planned.append((gid, gid_to_name[gid], new))
            if len({p[2] for p in planned}) == len(planned):
                for gid, old, new in planned:
                    ops.append(RenameGroup(gid, old, new))
                    free_names.remove(new)
                    free_names.append(old)

        names = [model.groups[g] for g in gid_to_name]
        for _ in range(rng.randint(0, 4)):
            kind = rng.choice(["g", "n", "s", "rm", "mask", "unmask"])
            key = rng.choice(KEYS)
            if kind == "g":
                ops.append(SetOverride(Ident.global_(), key, rng.randint(0, 4)))
            elif kind == "n":
                ops.append(
                    SetOverride(Ident.namespace(rng.choice(names)), key, rng.randint(0, 4))
                )
            elif kind == "s":
                ops.append(
                    SetOverride(
                        Ident.service(rng.choice(names), rng.choice(SERVICES)),
                        key,
                        rng.randint(0, 4),
                    )
                )
            elif kind == "rm":
                if rng.random() < 0.5:
                    ops.append(RemoveOverride(Ident.namespace(rng.choice(names)), key))
                else:
                    ops.append(
                        RemoveOverride(
                            Ident.service(rng.choice(names), rng.choice(SERVICES)), key
                        )
                    )
            elif kind == "mask":
                if rng.random() < 0.5:
                    ops.append(AddMask(MaskTarget.for_namespace(rng.choice(names))))
                else:
                    ops.append(
                        AddMask(
                            MaskTarget.for_service(
                                rng.choice(names), rng.choice(SERVICES)
                            )
                        )
                    )
            else:
                if rng.random() < 0.5:
                    ops.append(RemoveMask(MaskTarget.for_namespace(rng.choice(names))))
                else:
                    ops.append(
                        RemoveMask(
                            MaskTarget.for_service(
                                rng.choice(names), rng.choice(SERVICES)
                            )
                        )
                    )
        return ops

    def test_direct_reads_and_replay_match_independent_model(self):
        rng = random.Random(20261130)
        center = ConfigCenter()
        model = Model()

        names = ["n0", "n1", "n2"]
        ops = [CreateGroup(n) for n in names]
        result = center.commit("bootstrap", ops)
        # 让模型拿到引擎分配的组身份（这是身份绑定，不是解析逻辑）。
        model.groups = {gid: state.name for gid, state in result.groups.items()}
        model.apply([])  # 空操作

        free = ["n3", "n4", "n5"]

        # 为每个组各建一个订阅，记录旧游标与基线，之后逐提交校验回放。
        sub_ids = {}
        baselines = {}
        cursors = {}
        for gid, name in model.groups.items():
            for service in SERVICES:
                sid = center.subscribe(name, service, f"sub-{gid.raw}-{service}")
                sub_ids[(gid, service)] = sid.subscription_id
                cursors[(gid, service)] = center.head
                baselines[(gid, service)] = dict(center.snapshot(gid, service))

        for seq in range(1, 151):
            ops = self._build_ops(rng, model, free)
            if not ops:
                continue
            # 模型先行验证合法性；若模型拒绝则跳过该批。
            trial = Model.__new__(Model)
            trial.__dict__.update(
                {
                    "groups": dict(model.groups),
                    "global_": dict(model.global_),
                    "ns": {k: dict(v) for k, v in model.ns.items()},
                    "svc": {k: dict(v) for k, v in model.svc.items()},
                    "masks": set(model.masks),
                }
            )
            try:
                trial.apply(ops)
            except AssertionError:
                continue

            center.commit(f"c{seq}", ops)
            model.apply(ops)

            for gid, name in model.groups.items():
                for service in SERVICES:
                    current = center.snapshot(gid, service)
                    # 1) 直接读取 == 独立模型
                    self.assertEqual(
                        as_tuples(current),
                        model.resolve(gid, service),
                        f"seq={seq} {name}/{service} 直接读取",
                    )
                    # 2) 旧游标 + 差量 == 直接读取
                    polled = center.poll(sub_ids[(gid, service)], cursor=cursors[(gid, service)])
                    self.assertEqual(
                        as_tuples(polled.values),
                        as_tuples(current),
                        f"seq={seq} {name}/{service} poll.values",
                    )
                    self.assertEqual(
                        apply_changes(baselines[(gid, service)], polled.changes),
                        dict(current),
                        f"seq={seq} {name}/{service} 差量回放",
                    )
                    # 3) 无状态重连（仅组身份 + 服务 + 旧游标）
                    resumed = center.resume(gid, service, cursors[(gid, service)])
                    self.assertEqual(resumed.changes, polled.changes)
                    self.assertEqual(
                        apply_changes(baselines[(gid, service)], resumed.changes),
                        dict(current),
                    )
                    # 推进客户端保存的游标与基线
                    cursors[(gid, service)] = polled.cursor
                    baselines[(gid, service)] = dict(current)

    def test_reconnect_replay_matches_direct_read(self):
        rng = random.Random(424242)
        center = ConfigCenter()
        center.commit("boot", [CreateGroup(n) for n in ["g0", "g1", "g2"]])
        gids = [center.group_id(n) for n in ["g0", "g1", "g2"]]

        cursor = center.head
        baseline = {gid: dict(center.snapshot(gid, "svc")) for gid in gids}
        sub_ids = {
            gid: center.subscribe(center.groups()[gid].name, "svc", f"s-{gid}").subscription_id
            for gid in gids
        }
        names = {gid: center.groups()[gid].name for gid in gids}
        spare = ["h0", "h1", "h2"]

        for step in range(60):
            gid = rng.choice(gids)
            kind = rng.choice(["set", "rm", "mask", "unmask", "rename", "global"])
            if kind == "set":
                ops = [SetOverride(Ident.service(names[gid], "svc"),
                                   rng.choice(KEYS), rng.randint(0, 3))]
            elif kind == "rm":
                ops = [RemoveOverride(Ident.service(names[gid], "svc"),
                                      rng.choice(KEYS))]
            elif kind == "mask":
                ops = [AddMask(MaskTarget.for_service(names[gid], "svc"))]
            elif kind == "unmask":
                ops = [RemoveMask(MaskTarget.for_service(names[gid], "svc"))]
            elif kind == "global":
                ops = [SetOverride(Ident.global_(), rng.choice(KEYS), rng.randint(0, 3))]
            else:
                new = spare.pop(0)
                spare.append(names[gid])
                ops = [RenameGroup(gid, names[gid], new)]
                names[gid] = new
            center.commit(f"step{step}", ops)

        for gid in gids:
            # 订阅 id 回放
            via_sub = center.poll(sub_ids[gid], cursor=cursor)
            self.assertEqual(
                apply_changes(baseline[gid], via_sub.changes),
                dict(center.snapshot(gid, "svc")),
            )
            # 无状态重连（只有组身份 + 服务 + 旧游标）
            via_resume = center.resume(gid, "svc", cursor)
            self.assertEqual(via_resume.changes, via_sub.changes)
            self.assertEqual(
                apply_changes(baseline[gid], via_resume.changes),
                dict(center.snapshot(gid, "svc")),
            )
            # changes_between 与 poll 一致
            self.assertEqual(
                center.changes_between(gid, "svc", cursor),
                via_sub.changes,
            )

    def test_replay_prefix_is_consistent_at_every_step(self):
        """对每个中间 seq，用旧游标 + 差量都能还原该 seq 的直接读取。"""
        center = ConfigCenter()
        center.commit("boot", [CreateGroup("a"), CreateGroup("b")])
        gid = center.group_id("a")
        center.commit("seed", [
            SetOverride(Ident.global_(), "k", 1),
            SetOverride(Ident.namespace("a"), "k", 2),
            SetOverride(Ident.service("a", "svc"), "k", 3),
        ])
        start = center.head
        baseline = dict(center.snapshot(gid, "svc"))

        center.commit("m1", [SetOverride(Ident.global_(), "k", 1)])
        center.commit("m2", [SetOverride(Ident.namespace("a"), "k", 2)])
        center.commit("m3", [RenameGroup(gid, "a", "z")])
        center.commit("m4", [AddMask(MaskTarget.for_service("z", "svc"))])
        center.commit("m5", [RemoveMask(MaskTarget.for_service("z", "svc"))])
        center.commit("m6", [RemoveOverride(Ident.service("z", "svc"), "k")])

        all_changes = center.changes_between(gid, "svc", start)
        seqs = [c.seq for c in all_changes]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(seqs), len(set(seqs)))

        for change in all_changes:
            running = apply_changes(baseline, [c for c in all_changes if c.seq <= change.seq])
            self.assertEqual(running, dict(center.snapshot_at(change.seq, gid, "svc")))
        self.assertEqual(apply_changes(baseline, all_changes), dict(center.snapshot(gid, "svc")))


if __name__ == "__main__":
    unittest.main()
