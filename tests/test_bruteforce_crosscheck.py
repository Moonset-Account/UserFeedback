"""交叉验证：用测试内独立实现的暴力穷举核对 plan() 的字典序最优性。"""
import itertools
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rwa_planner import Network, Request, plan, replay


def brute_force_optimum(net, reqs):
    """与求解器无关的独立实现：枚举每个申请的所有可行波长方案的所有组合。"""

    def assignments_for(req):
        out = []

        def rec(path, hops, i, waves):
            if i == len(hops):
                out.append((path, tuple(waves)))
                return
            u, v = hops[i]
            for w in net.wavelengths:
                if (u, v, w) in net.occupied:
                    continue
                if i > 0 and waves[-1] != w:
                    conv = net.converters.get(path[i])
                    if conv is None or (waves[-1], w) not in conv.pairs:
                        continue
                    if conv.slots - conv.used_slots < 1:
                        continue
                rec(path, hops, i + 1, waves + [w])

        for path in req.paths:
            path = tuple(path)
            rec(path, list(zip(path, path[1:])), 0, [])
        return out

    options = [assignments_for(r) + [None] for r in reqs]
    best_prio, best_slots = 0, 0
    for combo in itertools.product(*options):
        used = set()
        slots = {}
        prio = 0
        ok = True
        for r, a in zip(reqs, combo):
            if a is None:
                continue
            path, waves = a
            for (u, v), w in zip(zip(path, path[1:]), waves):
                if (u, v, w) in used:
                    ok = False
                used.add((u, v, w))
            for i in range(1, len(path) - 1):
                if waves[i - 1] != waves[i]:
                    slots[path[i]] = slots.get(path[i], 0) + 1
            prio += r.priority
        if not ok:
            continue
        if any(
            count > net.converters[n].slots - net.converters[n].used_slots
            for n, count in slots.items()
        ):
            continue
        total_slots = sum(slots.values())
        if prio > best_prio or (prio == best_prio and total_slots < best_slots):
            best_prio, best_slots = prio, total_slots
    return best_prio, best_slots


def simple_paths(net, src, dst, max_len=4):
    found = []

    def rec(path):
        if len(path) > max_len:
            return
        if path[-1] == dst:
            found.append(tuple(path))
            return
        for u, v in net.links:
            if u == path[-1] and v not in path:
                rec(path + (v,))

    rec((src,))
    return found


class CrossCheckTest(unittest.TestCase):
    def check(self, net, reqs):
        res = plan(net, reqs)
        expected = brute_force_optimum(net, reqs)
        self.assertEqual(
            (res.total_priority, res.total_slots),
            expected,
            f"plan 目标值 {res.total_priority, res.total_slots} != 穷举最优 {expected}",
        )
        report = replay(net, reqs, res.admitted)
        self.assertTrue(report.ok, report.violations)
        self.assertEqual(report.total_priority, res.total_priority)
        self.assertEqual(report.total_slots, res.total_slots)

    def test_converter_chain(self):
        net = Network((0, 1))
        net.add_link("A", "B")
        net.add_link("B", "C")
        net.add_existing(["A", "B"], 0)
        net.add_existing(["B", "C"], 1)
        net.add_converter("B", [(1, 0)], 1)
        reqs = [
            Request("r1", "A", "C", 5, (("A", "B", "C"),)),
            Request("r2", "A", "B", 4, (("A", "B"),)),
        ]
        self.check(net, reqs)

    def test_two_paths_and_converter(self):
        net = Network((0, 1))
        for u, v in [("A", "B"), ("B", "C"), ("A", "D"), ("D", "C")]:
            net.add_link(u, v)
        net.add_existing(["A", "B"], 1)
        net.add_existing(["A", "D"], 1)
        net.add_existing(["D", "C"], 0)
        net.add_converter("D", [(0, 1)], 1)
        reqs = [
            Request("r1", "A", "C", 5, (("A", "B", "C"),)),
            Request("r2", "A", "C", 5, (("A", "B", "C"), ("A", "D", "C"))),
        ]
        self.check(net, reqs)

    def test_random_small_networks(self):
        rng = random.Random(20261204)
        for trial in range(8):
            nodes = ["N0", "N1", "N2", "N3"]
            net = Network((0, 1, 2))
            for u in nodes:
                for v in nodes:
                    if u != v and rng.random() < 0.45:
                        net.add_link(u, v)
            # 随机已有占用
            for u, v in sorted(net.links):
                for w in net.wavelengths:
                    if rng.random() < 0.2:
                        net.add_existing([u, v], w)
            # 随机转换器
            for n in nodes:
                if rng.random() < 0.4:
                    pairs = [
                        (a, b)
                        for a in net.wavelengths
                        for b in net.wavelengths
                        if a != b and rng.random() < 0.5
                    ]
                    net.add_converter(n, pairs, rng.randint(0, 2))
            # 随机申请
            reqs = []
            for k in range(rng.randint(0, 4)):
                src, dst = rng.sample(nodes, 2)
                paths = simple_paths(net, src, dst)
                rng.shuffle(paths)
                reqs.append(
                    Request(f"q{k}", src, dst, rng.randint(1, 9), tuple(paths[:3]))
                )
            self.check(net, reqs)


if __name__ == "__main__":
    unittest.main()
