"""Common-prefix / non-anticipativity guarantees and notification timing."""

import unittest

from demand_scheduler import (
    BatterySpec,
    Scenario,
    build_tree,
    make_notice,
    make_problem,
    solve,
)


def three_world_problem(**overrides):
    bat = BatterySpec(
        capacity_steps=10, initial_soc=4,
        charge_rate_steps=3, discharge_rate_steps=5,
        charge_efficiency="0.95", discharge_efficiency="0.95",
    )
    n_a = make_notice("NA", arrive_at=2, start=4, end=5, grid_cap=5)
    n_b = make_notice("NB", arrive_at=5, start=7, end=8, grid_cap=6)
    normal = Scenario("normal", kind="normal")
    world_a = Scenario("world_a", kind="curtailment", notices=(n_a,))
    world_b = Scenario("world_b", kind="curtailment", notices=(n_b,))
    params = dict(
        loads=[6, 6, 6, 8, 9, 9, 9, 10, 10, 10],
        prices=["0.3", "0.3", "0.3", "0.6", "0.9", "0.9", "0.9",
                "1.2", "1.2", "1.2"],
        battery=bat,
        scenarios=(normal, world_a, world_b),
        pre_draws=[8, 8],
        demand_price="6",
        maintenance_end=2,
        maintenance_min_soc=7,
    )
    params.update(overrides)
    return make_problem(**params)


class TestCommonPrefix(unittest.TestCase):
    def test_shared_root_action_identical_for_all_scenarios(self):
        p = three_world_problem()
        tree = build_tree(p)
        sol = solve(p)
        # At t=0 nobody has received any notice -> exactly one root node.
        self.assertEqual(len(tree.roots), 1)
        root = tree.roots[0]
        u0 = sol.policy_action[root]
        for i, sc in enumerate(p.scenarios):
            self.assertEqual(tree.node_at[0][i], root)
            tr = sol.scenario_results[sc.scenario_id].traces[0]
            self.assertEqual(tr.action_u, u0)
            self.assertEqual(tr.node_id, root)

    def test_grouped_scenarios_use_same_action_at_each_depth(self):
        p = three_world_problem()
        sol = solve(p)
        tree = sol.tree
        for t in range(p.T):
            groups: dict[int, list[int]] = {}
            for i in range(len(p.scenarios)):
                groups.setdefault(tree.node_at[t][i], []).append(i)
            for nid, members in groups.items():
                u = sol.policy_action[nid]
                for i in members:
                    tr = sol.scenario_results[p.scenarios[i].scenario_id].traces[t]
                    self.assertEqual(tr.node_id, nid)
                    self.assertEqual(tr.action_u, u)

    def test_table_partitions_scenarios_per_segment(self):
        p = three_world_problem()
        sol = solve(p)
        for t in range(p.T):
            rows = [r for r in sol.action_rows if r.t == t]
            listed = sorted(sid for r in rows for sid in r.member_scenario_ids)
            self.assertEqual(listed, sorted(s.scenario_id for s in p.scenarios))

    def test_notice_visibility_boundary_drives_tree_split(self):
        p = three_world_problem()
        tree = build_tree(p)
        ia = [i for i, s in enumerate(p.scenarios) if s.scenario_id == "world_a"][0]
        ino = [i for i, s in enumerate(p.scenarios) if s.scenario_id == "normal"][0]
        # NA arrives at boundary 2: before t=2 world_a shares the empty
        # signature node with normal; at t=2 its signature contains NA and the
        # two scenarios are in different nodes.
        for t in (0, 1):
            self.assertEqual(tree.signatures[t][ia], ())
            self.assertEqual(tree.node_at[t][ia], tree.node_at[t][ino])
        self.assertTrue(any(fp[0] == "NA" for fp in tree.signatures[2][ia]))
        self.assertNotEqual(tree.node_at[2][ia], tree.node_at[2][ino])
        # NB arrives at boundary 5 for world_b.
        ib = [i for i, s in enumerate(p.scenarios) if s.scenario_id == "world_b"][0]
        self.assertEqual(tree.node_at[4][ib], tree.node_at[4][ino])
        self.assertNotEqual(tree.node_at[5][ib], tree.node_at[5][ino])

    def test_decision_at_t_does_not_use_future_notice(self):
        # Directly check the information rule: a notice with arrive_at=b is
        # absent from signatures at t<b and present at t>=b.
        p = three_world_problem()
        tree = build_tree(p)
        ib = [i for i, s in enumerate(p.scenarios) if s.scenario_id == "world_b"][0]
        self.assertFalse(any(fp[0] == "NB" for fp in tree.signatures[4][ib]))
        self.assertTrue(any(fp[0] == "NB" for fp in tree.signatures[5][ib]))

    def test_notice_at_starting_boundary_creates_separate_roots(self):
        n0 = make_notice("N0", arrive_at=0, start=0, end=1, grid_cap=6)
        p = make_problem(
            loads=[6, 6, 9, 9],
            prices=[0.3, 0.3, 1.0, 1.0],
            battery=BatterySpec(8, 4, 3, 5),
            scenarios=[
                Scenario("informed", kind="curtailment", notices=(n0,)),
                Scenario("uninformed", kind="normal"),
            ],
            pre_draws=[7, 7],
            demand_price=5,
        )
        tree = build_tree(p)
        self.assertEqual(len(tree.roots), 2)
        sol = solve(p)
        t0_rows = [r for r in sol.action_rows if r.t == 0]
        self.assertEqual(len(t0_rows), 2)
        self.assertTrue(all(r.feasible for r in sol.scenario_results.values()))


if __name__ == "__main__":
    unittest.main()
