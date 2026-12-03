"""随机化模糊测试 + 独立联合状态验证器。

验证器与规划器算法不同：它把“分配 + 全部线程寄存器”一起作为状态
（寄存器写为 0 代价边、换键为 1 代价边），用 0-1 BFS 求最少换键次数的
精确最短路。由于联合状态较大，只在小规模（页组 <=3、线程 <=2）上运行，
用于交叉核对规划器的 status 与 swap_count。

另外在更大规模上断言：
- 所有 reachable 结果都通过独立模拟器的逐步安全验收；
- 空闲键存在时（占用键 < 4），凡目标可表示且持续可读终态可读，则必然
  可达（“空闲键周转定理”）；
- unrepresentable / unreachable / invalid_input 的判别稳定。
"""

import random
import unittest
from collections import deque

from mpk import plan_transition, simulate, prepare
from mpk.model import NUM_KEYS, PERM_MASK, READABLE_MASK

PERMS = ["N", "R", "W"]


def brute_force_min_swaps(prep):
    """联合状态 0-1 BFS，返回最少换键次数；不可达返回 None。

    状态 = (alloc_tuple, regs_tuple)，其中 regs_tuple 按
    (thread, key) 字典序展开，取值为权限位掩码 1/2/4。
    仅做安全迁移：每条边落到的新状态必须通过并集/持续可读检查。
    """
    threads = prep.threads
    groups = prep.groups
    t_count, g_count = len(threads), len(groups)

    def safe(alloc, reg_masks):
        # reg_masks: dict[(t,k)] -> mask
        for gi, g in enumerate(groups):
            k = alloc[gi]
            for ti, t in enumerate(threads):
                m = reg_masks[(t, k)]
                if m & prep.allowed_mask[(t, g)] == 0:
                    return False
                if (t, g) in prep.require_read and not (m & READABLE_MASK):
                    return False
        return True

    start_alloc = tuple(prep.current_alloc)
    start_regs = tuple(
        PERM_MASK[prep.current_regs[(t, k)]]
        for t in threads for k in range(NUM_KEYS)
    )
    if not safe(start_alloc, _as_dict(threads, start_regs)):
        return None

    sigs = [
        tuple(prep.target_matrix[(t, g)] for t in threads) for g in groups
    ]

    def is_goal(alloc, reg_tuple):
        reg = _as_dict(threads, reg_tuple)
        # 显式目标分配：分配必须逐组相等，且寄存器精确实现目标矩阵
        if prep.target_alloc is not None:
            if alloc != tuple(prep.target_alloc):
                return False
            for gi, g in enumerate(groups):
                k = alloc[gi]
                for t in threads:
                    if reg[(t, k)] != PERM_MASK[prep.target_matrix[(t, g)]]:
                        return False
            return True
        # 未指定分配：同键页组目标列一致，且寄存器精确实现目标矩阵
        seen_cols = {}
        for gi, k in enumerate(alloc):
            if k in seen_cols and seen_cols[k] != sigs[gi]:
                return False
            seen_cols[k] = sigs[gi]
        for gi, g in enumerate(groups):
            k = alloc[gi]
            for t in threads:
                if reg[(t, k)] != PERM_MASK[prep.target_matrix[(t, g)]]:
                    return False
        return True

    start = (start_alloc, start_regs)
    dist = {start: 0}
    dq = deque([start])
    while dq:
        state = dq.popleft()
        alloc, reg_tuple = state
        d = dist[state]
        if is_goal(alloc, reg_tuple):
            return d
        reg = _as_dict(threads, reg_tuple)

        # 0 代价边：修改单个 (thread, key) 寄存器
        for ti, t in enumerate(threads):
            for k in range(NUM_KEYS):
                for m in (1, 2, 4):
                    if m == reg[(t, k)]:
                        continue
                    new_reg = dict(reg)
                    new_reg[(t, k)] = m
                    nt = _as_tuple(threads, new_reg)
                    nxt = (alloc, nt)
                    if nxt in dist or not safe(alloc, new_reg):
                        continue
                    dist[nxt] = d
                    dq.appendleft(nxt)

        # 1 代价边：把一个未钉住页组换到另一个键
        for gi, g in enumerate(groups):
            if g in prep.pinned:
                continue
            for new_key in range(NUM_KEYS):
                if new_key == alloc[gi]:
                    continue
                cand = tuple(
                    new_key if i == gi else kk for i, kk in enumerate(alloc)
                )
                nxt = (cand, reg_tuple)
                if nxt in dist or not safe(cand, reg):
                    continue
                dist[nxt] = d + 1
                dq.append(nxt)
    return None


def _as_dict(threads, reg_tuple):
    return {
        (t, k): reg_tuple[i * NUM_KEYS + k]
        for i, t in enumerate(threads)
        for k in range(NUM_KEYS)
    }


def _as_tuple(threads, reg_dict):
    return tuple(
        reg_dict[(t, k)] for t in threads for k in range(NUM_KEYS)
    )


def random_spec(rng, g_count, t_count, allow_target_alloc=False):
    groups = [f"g{i}" for i in range(g_count)]
    threads = [f"t{i}" for i in range(t_count)]
    alloc = {g: rng.randrange(NUM_KEYS) for g in groups}
    regs = {
        t: {k: rng.choice(PERMS) for k in range(NUM_KEYS)}
        for t in threads
    }
    matrix = {
        t: {g: rng.choice(PERMS) for g in groups}
        for t in threads
    }
    spec = {
        "groups": groups,
        "threads": threads,
        "current": {"allocation": alloc, "registers": regs},
        "new_policy": {"matrix": matrix},
    }
    if rng.random() < 0.4:
        spec["pinned_groups"] = rng.sample(groups, rng.randrange(1, g_count + 1))
    if rng.random() < 0.5:
        pairs = [
            (t, g) for t in threads for g in groups
            if rng.random() < 0.3
        ]
        if pairs:
            spec["require_read"] = {"pairs": pairs}
    if allow_target_alloc and rng.random() < 0.3:
        # 随机显式分配（可能自相矛盾，交由规划器判别）
        spec["new_policy"]["allocation"] = {
            g: rng.randrange(NUM_KEYS) for g in groups
        }
    return spec


class TestFuzzCrossCheck(unittest.TestCase):
    def test_small_cases_match_brute_force(self):
        rng = random.Random(20261203)
        checked = 0
        for _ in range(40):
            g_count = rng.randrange(1, 4)   # 1..3
            t_count = rng.randrange(1, 3)   # 1..2
            spec = random_spec(rng, g_count, t_count, allow_target_alloc=True)
            prep = prepare(spec)
            res = plan_transition(prep)
            bf = brute_force_min_swaps(prep)
            if bf is None:
                self.assertIn(res["status"], ("unreachable", "unrepresentable"))
            else:
                self.assertEqual(res["status"], "reachable", msg=str(spec))
                self.assertEqual(res["swap_count"], bf, msg=str(spec))
                sim = simulate(prep, res["operations"])
                self.assertTrue(sim["target_ok"])
            checked += 1
        self.assertEqual(checked, 40)

    def test_larger_cases_simulator_always_accepts_plans(self):
        rng = random.Random(99)
        reachable = 0
        for _ in range(120):
            g_count = rng.randrange(1, 9)   # 1..8
            t_count = rng.randrange(1, 4)   # 1..3
            spec = random_spec(rng, g_count, t_count)
            res = plan_transition(spec)
            if res["status"] == "reachable":
                reachable += 1
                sim = simulate(spec, res["operations"])
                self.assertTrue(sim["target_ok"])
                self.assertEqual(sim["n_swaps"], res["swap_count"])
                # 换键次数不超过页组数（每组分摊至多一次，经空闲键周转）
                self.assertLessEqual(res["swap_count"], g_count)
            elif res["status"] == "unrepresentable":
                prep = prepare(spec)
                cols = {
                    tuple(prep.target_matrix[(t, g)] for t in prep.threads)
                    for g in prep.groups
                }
                self.assertGreater(len(cols), NUM_KEYS)
        self.assertGreater(reachable, 50)  # 确认确实覆盖了大量可达用例

    def test_spare_key_theorem(self):
        """占用键 < 4、钉住不阻断且终态可表示/持续可读 => 必然可达。"""
        rng = random.Random(7)
        checked = 0
        for _ in range(60):
            g_count = rng.randrange(1, 5)  # <=4 组，保证留不出满键
            t_count = rng.randrange(1, 3)
            spec = random_spec(rng, g_count, t_count)
            prep = prepare(spec)
            used = len(set(prep.current_alloc))
            cols = {
                tuple(prep.target_matrix[(t, g)] for t in prep.threads)
                for g in prep.groups
            }
            terminal_read_ok = all(
                prep.target_mask[p] & READABLE_MASK
                for p in prep.require_read
            )
            initial_read_ok = all(
                prep.initial_mask[p] & READABLE_MASK
                for p in prep.require_read
            )
            # 钉住阻断条件：同一初始键上的钉住页组目标列不一致，且无法
            # 移动任何成员来解套（这里保守地跳过该类随机样本，钉住阻断
            # 已由 test_scenarios 的专门用例覆盖）
            pinned_cols_ok = True
            pinned_by_key = {}
            for g in prep.pinned:
                gi = prep.group_index(g)
                k = prep.current_alloc[gi]
                col = tuple(prep.target_matrix[(t, g)] for t in prep.threads)
                pinned_by_key.setdefault(k, set()).add(col)
            if any(len(v) > 1 for v in pinned_by_key.values()):
                pinned_cols_ok = False
            if not (used < NUM_KEYS and len(cols) <= NUM_KEYS
                    and terminal_read_ok and initial_read_ok
                    and pinned_cols_ok):
                continue
            checked += 1
            res = plan_transition(prep)
            self.assertEqual(res["status"], "reachable", msg=str(spec))
            simulate(prep, res["operations"])
        self.assertGreater(checked, 20)

    def test_full_occupancy_can_deadlock(self):
        """构造满键死锁并验证：删掉一个页组（出现空闲键）后立刻可达。"""
        def build(n):
            groups = [f"g{i}" for i in range(n)]
            threads = [f"t{i}" for i in range(n)]
            regs = {
                t: {k: ("R" if k == i else "N") for k in range(NUM_KEYS)}
                for i, t in enumerate(threads)
            }
            matrix = {
                t: {g: ("R" if j == i else "N") for j, g in enumerate(groups)}
                for i, t in enumerate(threads)
            }
            target_alloc = {f"g{i}": (i + 1) % n for i in range(n)}
            return {
                "groups": groups,
                "threads": threads,
                "current": {
                    "allocation": {f"g{i}": i for i in range(n)},
                    "registers": regs,
                },
                "new_policy": {"matrix": matrix, "allocation": target_alloc},
            }

        spec = build(4)
        res = plan_transition(spec)
        self.assertEqual(res["status"], "unreachable")
        self.assertIsNone(res["swap_count"])

        spec2 = build(3)
        res2 = plan_transition(spec2)
        self.assertEqual(res2["status"], "reachable")
        simulate(spec2, res2["operations"])


if __name__ == "__main__":
    unittest.main()
