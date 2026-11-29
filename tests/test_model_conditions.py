"""Tests for graph construction, reference validation and condition domains."""

import unittest

from event_audit import (
    Edge,
    EventGraph,
    EventGraphError,
    NodeType,
)
from event_audit.conditions import (
    condition_domains,
    edge_active,
    iter_scenarios,
)
from event_audit.resolve import resolve


def base_graph() -> EventGraph:
    g = EventGraph()
    g.create("c_r", "r")
    g.register("reg1", "r")
    g.destroy("d_r", "r")
    g.link("c_r", "reg1", "d_r")
    return g


class ModelValidationTests(unittest.TestCase):
    def test_duplicate_node_id_rejected(self) -> None:
        g = EventGraph()
        g.create("x", "r")
        with self.assertRaises(EventGraphError):
            g.create("x", "s")

    def test_edge_to_unknown_node_rejected(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        with self.assertRaises(EventGraphError):
            g.add_edge("c", "ghost")

    def test_duplicate_edge_rejected(self) -> None:
        g = base_graph()
        with self.assertRaises(EventGraphError):
            g.add_edge("c_r", "reg1")

    def test_label_requires_condition_and_branch(self) -> None:
        with self.assertRaises(EventGraphError):
            Edge("a", "b", condition="c1")
        with self.assertRaises(EventGraphError):
            Edge("a", "b", branch="b1")

    def test_cycle_rejected(self) -> None:
        g = EventGraph()
        g.create("a", "ra")
        g.create("b", "rb")
        g.add_edge("a", "b")
        g.add_edge("b", "a")
        with self.assertRaises(EventGraphError):
            resolve(g)

    def test_unknown_resource_reference_rejected(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.barrier("bar", "ghost")
        g.link("c", "bar")
        with self.assertRaises(EventGraphError):
            resolve(g)

    def test_unknown_registration_reference_rejected(self) -> None:
        g = base_graph()
        g.cancel_ack("ack", "nope")
        g.link("reg1", "ack", "d_r")
        with self.assertRaises(EventGraphError):
            resolve(g)

    def test_duplicate_registration_id_rejected(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg1", "r", registration_id="shared")
        g.register("reg2", "r", registration_id="shared")
        with self.assertRaises(EventGraphError):
            resolve(g)

    def test_duplicate_resource_creation_rejected(self) -> None:
        g = EventGraph()
        g.create("c1", "r")
        g.create("c2", "r")
        with self.assertRaises(EventGraphError):
            resolve(g)

    def test_unknown_parent_rejected(self) -> None:
        g = EventGraph()
        g.create("c", "r", parent="ghost")
        with self.assertRaises(EventGraphError):
            resolve(g)

    def test_alias_chain_resolves_to_canonical(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.alias("a1", "r", "r_alias")
        g.alias("a2", "r_alias", "r_alias2")
        g.barrier("bar", "r_alias2")
        g.link("c", "a1", "a2", "bar")
        resolved = resolve(g)
        self.assertEqual(resolved.canonical["r_alias"], "r")
        self.assertEqual(resolved.canonical["r_alias2"], "r")

    def test_alias_conflict_rejected(self) -> None:
        g = EventGraph()
        g.create("c1", "r")
        g.create("c2", "s")
        g.alias("a1", "r", "x")
        g.alias("a2", "s", "x")
        with self.assertRaises(EventGraphError):
            resolve(g)

    def test_alias_cycle_rejected(self) -> None:
        g = EventGraph()
        g.alias("a1", "b", "a")
        g.alias("a2", "a", "b")
        with self.assertRaises(EventGraphError):
            resolve(g)

    def test_resource_parent_cycle_rejected(self) -> None:
        g = EventGraph()
        g.create("c1", "r", parent="s")
        g.create("c2", "s", parent="r")
        with self.assertRaises(EventGraphError):
            resolve(g)


class ConditionDomainTests(unittest.TestCase):
    def test_domain_collects_branches_in_first_seen_order(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.destroy("d1", "r")
        g.destroy("d2", "r")
        g.add_edge("c", "d1", condition="mode", branch="fast")
        g.add_edge("c", "d2", condition="mode", branch="slow")
        domains = condition_domains(g)
        self.assertEqual(domains, {"mode": ("fast", "slow")})

    def test_scenarios_cartesian_product(self) -> None:
        domains = {"c1": ("a", "b"), "c2": ("x",)}
        scenarios = list(iter_scenarios(domains))
        self.assertEqual(
            scenarios,
            [
                {"c1": "a", "c2": "x"},
                {"c1": "b", "c2": "x"},
            ],
        )
        self.assertEqual(list(iter_scenarios({})), [{}])

    def test_edge_activity(self) -> None:
        uncond = Edge("a", "b")
        labeled = Edge("a", "b", condition="c1", branch="b1")
        self.assertTrue(edge_active(uncond, {"c1": "b2"}))
        self.assertTrue(edge_active(labeled, {"c1": "b1"}))
        self.assertFalse(edge_active(labeled, {"c1": "b2"}))

    def test_node_type_enum_values(self) -> None:
        self.assertEqual(NodeType.CREATE.value, "create")
        self.assertEqual(NodeType.CANCEL_ACK.value, "cancel_ack")


if __name__ == "__main__":
    unittest.main()
