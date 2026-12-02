"""随机合成数据交叉验证：独立暴力枚举核对求解器结论。

不依赖被测求解器的任何内部判定，约束检查在测试内独立实现：
- 条款互斥、恰好选一（枚举天然保证）
- 义务沿三种关系按规则表传递（独立 BFS）
- 冲突义务对、禁用义务
"""

from __future__ import annotations

import itertools
import random
import unittest

from supplychain import AuditModel, audit_media
from supplychain.solver import Problem

OBLIGATIONS = ["o1", "o2", "o3", "o4"]
RELATIONS = ["static_inclusion", "dynamic_linking", "separate_process"]


def _generate(seed: int) -> dict:
    rng = random.Random(seed)
    n_versions = rng.randint(2, 4)
    versions = [(f"c{i}", "1") for i in range(n_versions)]

    components = []
    global_terms: list[str] = []
    term_obligations: dict[str, frozenset[str]] = {}
    for cid, ver in versions:
        terms = []
        for t in range(rng.randint(1, 3)):
            tid = f"t{t}"
            gid = f"{cid}/{ver}#{tid}"
            global_terms.append(gid)
            obs = frozenset(
                rng.sample(OBLIGATIONS, rng.randint(0, 2))
            )
            term_obligations[gid] = obs
            terms.append({"term_id": tid, "obligations": sorted(obs)})
        components.append(
            {"component": cid, "version": ver, "terms": terms}
        )

    # 随机互斥（只在已生成条款间）
    for term in components:
        for t in term["terms"]:
            gid = f"{term['component']}/{term['version']}#{t['term_id']}"
            if rng.random() < 0.25:
                candidate = rng.choice(global_terms)
                if candidate != gid:
                    t["incompatible_terms"] = [candidate]

    # DAG 关系：只允许 i < j 的边
    relationships = []
    for i in range(n_versions):
        for j in range(i + 1, n_versions):
            if rng.random() < 0.5:
                relationships.append(
                    {
                        "relation": rng.choice(RELATIONS),
                        "upper": {
                            "component": versions[i][0],
                            "version": versions[i][1],
                        },
                        "lower": {
                            "component": versions[j][0],
                            "version": versions[j][1],
                        },
                    }
                )

    rule_table = {
        rel: rng.sample(OBLIGATIONS, rng.randint(0, 3)) for rel in RELATIONS
    }

    # 每个版本至少在一个包中出现
    files = [
        {
            "path": f"f{i}",
            "component": cid,
            "version": ver,
        }
        for i, (cid, ver) in enumerate(versions)
    ]
    split = rng.randint(1, len(files))
    packages = [
        {"package_id": "p1", "files": files[:split]},
        {"package_id": "p2", "files": files[split:]},
    ]
    packages = [p for p in packages if p["files"]]

    conflict_pairs = []
    if rng.random() < 0.5:
        a, b = rng.sample(OBLIGATIONS, 2)
        conflict_pairs.append([a, b])
    forbidden = rng.sample(OBLIGATIONS, 1) if rng.random() < 0.4 else []

    return {
        "components": components,
        "packages": packages,
        "relationships": relationships,
        "rule_table": rule_table,
        "conflicting_obligations": conflict_pairs,
        "forbidden_obligations": forbidden,
        "notices": {o: f"声明-{o}" for o in OBLIGATIONS},
    }


def _independent_check(data: dict) -> tuple[bool, int]:
    """返回 (是否可行, 可行时的最小声明数；不可行时为 -1)。"""
    present = sorted(
        {(f["component"], f["version"]) for p in data["packages"] for f in p["files"]}
    )
    term_lists: dict[tuple[str, str], list[str]] = {}
    own_obs: dict[tuple[tuple[str, str], str], frozenset[str]] = {}
    mutex: set[frozenset[str]] = set()
    for comp in data["components"]:
        v = (comp["component"], comp["version"])
        if v not in present:
            continue
        term_lists[v] = [t["term_id"] for t in comp["terms"]]
        for t in comp["terms"]:
            gid = f"{v[0]}/{v[1]}#{t['term_id']}"
            own_obs[(v, t["term_id"])] = frozenset(t["obligations"])
            for other in t.get("incompatible_terms", []):
                mutex.add(frozenset((gid, other)))

    # 独立 BFS 可达
    adj: dict[str, dict[tuple[str, str], list[tuple[str, str]]]] = {
        rel: {} for rel in RELATIONS
    }
    for r in data["relationships"]:
        upper = (r["upper"]["component"], r["upper"]["version"])
        lower = (r["lower"]["component"], r["lower"]["version"])
        adj[r["relation"]].setdefault(upper, []).append(lower)
    propagated = {rel: frozenset(data["rule_table"].get(rel, [])) for rel in RELATIONS}

    def reach(start: tuple[str, str], obligation: str) -> set[tuple[str, str]]:
        seen: set[tuple[str, str]] = set()
        frontier = [start]
        while frontier:
            node = frontier.pop()
            for rel in RELATIONS:
                if obligation not in propagated[rel]:
                    continue
                for nxt in adj[rel].get(node, ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        frontier.append(nxt)
        return seen

    best_cost: int | None = None
    choices_product = itertools.product(
        *[term_lists[v] for v in present]
    )
    for combo in choices_product:
        chosen = dict(zip(present, combo))
        gids = {f"{v[0]}/{v[1]}#{tid}" for v, tid in chosen.items()}
        if any(pair.issubset(gids) for pair in mutex):
            continue

        effective: dict[tuple[str, str], set[str]] = {}
        ok = True
        for v in present:
            obs = set(own_obs[(v, chosen[v])])
            for obligation in OBLIGATIONS:
                for lower in reach(v, obligation):
                    if lower in chosen and obligation in own_obs[(lower, chosen[lower])]:
                        obs.add(obligation)
                        break
            effective[v] = obs
            if any(o in data["forbidden_obligations"] for o in obs):
                ok = False
                break
            for pair in data["conflicting_obligations"]:
                if set(pair).issubset(obs):
                    ok = False
                    break
        if not ok:
            continue

        notice_set: set[str] = set()
        for v in present:
            notice_set.update(own_obs[(v, chosen[v])])
        cost = len(notice_set)
        best_cost = cost if best_cost is None else min(best_cost, cost)

    return (best_cost is not None), (best_cost if best_cost is not None else -1)


class RandomCrossValidationTest(unittest.TestCase):
    def test_40_random_instances(self) -> None:
        mus_checked = 0
        for seed in range(40):
            with self.subTest(seed=seed):
                data = _generate(seed)
                ind_feasible, ind_cost = _independent_check(data)

                model = AuditModel.from_dict(data)
                problem = Problem.build(model)
                try:
                    cost, _assignment = problem.optimize_notices()
                    lib_feasible = True
                except Exception as exc:  # noqa: BLE001 - 对比用
                    self.assertIsInstance(exc, Exception)
                    lib_feasible = False
                    cost = -1

                self.assertEqual(lib_feasible, ind_feasible)
                if ind_feasible:
                    self.assertEqual(cost, ind_cost)
                    result = audit_media(data)
                    self.assertTrue(result.releasable)
                    self.assertEqual(result.distinct_notice_count, ind_cost)
                else:
                    result = audit_media(data)
                    self.assertFalse(result.releasable)
                    self.assertTrue(result.minimal_core_verified)
                    full = frozenset(a.atom_id for a in problem.atoms)
                    for item in result.conflict_items:
                        self.assertTrue(
                            Problem.build(
                                model, full - {item.atom_id}
                            ).is_satisfiable()
                        )
                    mus_checked += 1
        # 随机种子集合中应至少覆盖到不可发布实例，否则测试区分度不足
        self.assertGreater(mus_checked, 0, "随机数据未产生不可发布实例")


if __name__ == "__main__":
    unittest.main()
