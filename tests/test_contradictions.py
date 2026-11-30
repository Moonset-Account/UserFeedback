"""题面点名的矛盾场景：反向路径不同、两处封装互相抵消，以及可复算性。"""

import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

from mtu_attribution import (
    CODE_BOUND_CONFLICT,
    CODE_NO_REJECTION_LITERAL,
    AttributionInput,
    Edge,
    Observation,
    Path,
    ProbeRecord,
    analyze,
    effective_wire_sizes,
)


def bounds_map(result) -> dict[str, tuple[int, int]]:
    return {b.edge_id: (b.mtu_min, b.mtu_max) for b in result.edge_bounds}


class ReversePathTest(unittest.TestCase):
    """去程与回程是不同的已登记路径，不能假设对称。"""

    def setUp(self) -> None:
        # 去程 a->b，回程 b->a，方向相反、路径 id 不同。
        self.edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        self.forward = Path("forward", ["a", "b"], [0, 0])
        self.reverse = Path("reverse", ["b", "a"], [0, 0])

    def test_contradiction_names_direction_specific_paths(self) -> None:
        records = [
            ProbeRecord(
                "fwd-delivery",
                Observation.DELIVERED,
                1800,
                ["forward"],
                note="去程送达",
            ),
            ProbeRecord(
                "rev-reject",
                Observation.REJECTED,
                1700,
                ["reverse"],
                note="回程尺寸拒绝",
            ),
        ]
        result = analyze(
            AttributionInput(self.edges, [self.forward, self.reverse], records)
        )
        self.assertFalse(result.consistent)
        self.assertEqual(result.feasible_scenarios, 0)
        # 回程第一跳 b 必须 <1700，但去程第二跳 b 已被钉到 >=1800；
        # 同理回程第二跳 a 与去程第一跳 a 冲突。逐边数值矛盾都应被记录，
        # 另外附带一条析取式全灭的 no_rejection_literal 摘要（edge_id 为空）。
        bound_conflicts = [
            c for c in result.contradictions if c.code == CODE_BOUND_CONFLICT
        ]
        self.assertEqual(
            {c.edge_id for c in bound_conflicts}, {"a", "b"}
        )
        for contradiction in bound_conflicts:
            self.assertEqual(contradiction.code, CODE_BOUND_CONFLICT)
            self.assertEqual(contradiction.lower_bound, 1800)
            self.assertEqual(contradiction.upper_bound, 1699)
            self.assertIn("forward", contradiction.path_ids)
            self.assertIn("reverse", contradiction.path_ids)
            # 证据同时携带两个方向的路径 id，可独立复算。
            kinds = {e.kind for e in contradiction.evidence}
            self.assertEqual(kinds, {"delivery", "rejection"})
            paths = {e.path_id for e in contradiction.evidence}
            self.assertEqual(paths, {"forward", "reverse"})
        # 摘要记录覆盖整条回程候选路径，逐段证据齐全。
        summaries = [
            c
            for c in result.contradictions
            if c.code == CODE_NO_REJECTION_LITERAL
        ]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0].path_ids, ("reverse",))
        self.assertEqual(
            sorted(e.edge_id for e in summaries[0].evidence), ["a", "b"]
        )

    def test_forward_reverse_can_also_be_consistent(self) -> None:
        # 回程拒绝的尺寸比去程送达需求大，方向不同不必然矛盾。
        records = [
            ProbeRecord("fwd", Observation.DELIVERED, 1500, ["forward"]),
            ProbeRecord("rev", Observation.REJECTED, 1900, ["reverse"]),
        ]
        result = analyze(
            AttributionInput(self.edges, [self.forward, self.reverse], records)
        )
        self.assertTrue(result.consistent)
        self.assertEqual(
            bounds_map(result), {"a": (1500, 2000), "b": (1500, 2000)}
        )
        fault = result.faults[0]
        self.assertEqual(set(fault.possible_fault_edges), {"a", "b"})


class CancellingOverheadTest(unittest.TestCase):
    """两处封装一增一减互相抵消：净开销为零但逐段约束仍存在。"""

    def setUp(self) -> None:
        # 进入 a 时 +100（隧道加头），进入 b 时 -100（解封装），净变化 0。
        self.edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        self.path = Path("tunnel", ["a", "b"], [100, -100])

    def test_effective_sizes_cancel_to_original(self) -> None:
        self.assertEqual(effective_wire_sizes(self.path, 1500), (1600, 1500))

    def test_delivery_uses_segment_sizes_not_net_overhead(self) -> None:
        record = ProbeRecord("d1", Observation.DELIVERED, 1500, ["tunnel"])
        result = analyze(AttributionInput(self.edges, [self.path], [record]))
        self.assertTrue(result.consistent)
        # 净开销为零，但 a 实际承载 1600，不能只按原始 1500 判断。
        self.assertEqual(bounds_map(result)["a"], (1600, 2000))
        self.assertEqual(bounds_map(result)["b"], (1500, 2000))

    def test_cancellation_drives_contradiction_on_encapsulating_hop(self) -> None:
        # a 的候选上界只有 1550，却要承载封装后的 1600 -> 直接矛盾；
        # 只看净开销（=0）会误判为可行。
        edges = [Edge("a", 1000, 1550), Edge("b", 1000, 2000)]
        record = ProbeRecord("d1", Observation.DELIVERED, 1500, ["tunnel"])
        result = analyze(AttributionInput(edges, [self.path], [record]))
        self.assertFalse(result.consistent)
        contradiction = result.contradictions[0]
        self.assertEqual(contradiction.code, CODE_BOUND_CONFLICT)
        self.assertEqual(contradiction.edge_id, "a")
        self.assertEqual(contradiction.lower_bound, 1600)
        self.assertEqual(contradiction.upper_bound, 1550)
        evidence = contradiction.evidence[0]
        self.assertEqual(evidence.effective_size, 1600)
        self.assertEqual(evidence.kind, "delivery")

    def test_cancellation_rejection_skips_decapsulated_hop(self) -> None:
        # 路径有效尺寸：原始 S 在 a 段为 S+100，在 b 段解封装回到 S。
        # 送达 1490 把 b 钉到 >=1490、a 钉到 >=1590；再拒绝 1500：
        #   a 段有效 1600，字面量 MTU <= 1599，与 a 下界 1590 相容 -> 可违约；
        #   b 段有效 1500，字面量 MTU <= 1499，与 b 下界 1490 也相容……
        # 因此用候选域把 b 下界抬到 1500（模拟 b 被其他证据钉死），
        # b 的 1500 字面量死亡，故障唯一落在承载封装流量的 a。
        edges = [Edge("a", 1000, 2000), Edge("b", 1500, 2000)]
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1490, ["tunnel"]),
            ProbeRecord("x1", Observation.REJECTED, 1500, ["tunnel"]),
        ]
        result = analyze(AttributionInput(edges, [self.path], records))
        self.assertTrue(result.consistent)
        fault = result.faults[0]
        self.assertEqual(fault.unique_edge_id, "a")
        self.assertEqual(fault.possible_fault_edges, ("a",))
        # a：送达下界 1590，拒绝把上界压到 1599；b 保持候选下界 1500。
        self.assertEqual(bounds_map(result)["a"], (1590, 1599))
        self.assertEqual(bounds_map(result)["b"], (1500, 2000))

    def test_no_rejection_literal_when_cancellation_forces_all_hops(self) -> None:
        # 两段都被送达钉死在 >=1600（b 经另一记录抬高），再拒绝 1600 号
        # 探测时：a 需 <=1599、b 需 <=1499，两个字面量都不成立。
        path = Path("tunnel2", ["a", "b"], [100, -100])
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1500, ["tunnel2"]),
            ProbeRecord("d2", Observation.DELIVERED, 1600, ["tunnel2"]),
            ProbeRecord("x1", Observation.REJECTED, 1500, ["tunnel2"]),
        ]
        result = analyze(AttributionInput(self.edges, [path], records))
        self.assertFalse(result.consistent)
        codes = {c.code for c in result.contradictions}
        self.assertIn(CODE_NO_REJECTION_LITERAL, codes)
        no_literal = next(
            c for c in result.contradictions if c.code == CODE_NO_REJECTION_LITERAL
        )
        self.assertEqual(no_literal.record_ids, ("x1",))
        self.assertEqual(no_literal.path_ids, ("tunnel2",))
        # 证据逐段列出，复算者可看到 1600 与 1500 两个有效尺寸。
        self.assertEqual(
            sorted(e.effective_size for e in no_literal.evidence), [1500, 1600]
        )


class ContradictionRecomputabilityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.edges = [Edge("a", 1000, 2000), Edge("b", 1000, 2000)]
        self.paths = [
            Path("forward", ["a", "b"], [100, -100]),
            Path("reverse", ["b", "a"], [-100, 100]),
        ]

    def test_every_contradiction_is_recomputable_from_inputs(self) -> None:
        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1900, ["forward"]),
            ProbeRecord("x1", Observation.REJECTED, 1800, ["reverse"]),
        ]
        inp = AttributionInput(self.edges, self.paths, records)
        result = analyze(inp)
        self.assertFalse(result.consistent)
        self.assertGreaterEqual(len(result.contradictions), 1)

        path_map = inp.path_map
        record_map = {r.record_id: r for r in inp.records}
        for contradiction in result.contradictions:
            # 1) 引用的记录与路径必须真实存在。
            for record_id in contradiction.record_ids:
                self.assertIn(record_id, record_map)
            for path_id in contradiction.path_ids:
                self.assertIn(path_id, path_map)
            # 2) 证据里的有效尺寸必须能用输入的逐段开销独立复算出来。
            for evidence in contradiction.evidence:
                record = record_map[evidence.record_id]
                path = path_map[evidence.path_id]
                sizes = effective_wire_sizes(path, record.original_size)
                hop_index = path.edge_ids.index(evidence.edge_id)
                self.assertEqual(sizes[hop_index], evidence.effective_size)
            # 3) 数值界必须与证据推导一致：送达下界=有效尺寸，
            #    拒绝上界=有效尺寸-1，且下界严格大于上界。
            delivery_sizes = [
                e.effective_size for e in contradiction.evidence if e.kind == "delivery"
            ]
            rejection_sizes = [
                e.effective_size
                for e in contradiction.evidence
                if e.kind == "rejection"
            ]
            if delivery_sizes and rejection_sizes:
                self.assertEqual(
                    contradiction.lower_bound, max(delivery_sizes)
                )
                self.assertEqual(
                    contradiction.upper_bound, max(rejection_sizes) - 1
                )
                self.assertGreater(
                    contradiction.lower_bound, contradiction.upper_bound
                )

    def test_to_dict_is_json_ready(self) -> None:
        import json

        records = [
            ProbeRecord("d1", Observation.DELIVERED, 1900, ["forward"]),
            ProbeRecord("x1", Observation.REJECTED, 1800, ["reverse"]),
        ]
        result = analyze(AttributionInput(self.edges, self.paths, records))
        payload = result.to_dict()
        # 必须能被标准 json 原样序列化，便于离线复算与归档。
        encoded = json.dumps(payload, ensure_ascii=False)
        decoded = json.loads(encoded)
        self.assertFalse(decoded["consistent"])
        self.assertGreater(len(decoded["contradictions"]), 0)


if __name__ == "__main__":
    unittest.main()
