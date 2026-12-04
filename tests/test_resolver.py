"""Resolver tests: bindings, free variables, shadowing, coexistence edges."""

import unittest

from desensitizer import ast, parse, resolve


class TestResolver(unittest.TestCase):
    def test_variable_resolves_to_let_binding(self):
        tree = parse("let a = 1 in a + 2")
        resolver = resolve(tree)
        let_node = tree
        add_node = tree.body
        self.assertEqual(add_node.left.binding, let_node.binding_id)
        self.assertEqual(len(resolver.bindings), 1)

    def test_function_parameter_binding(self):
        tree = parse("fun p -> p")
        resolver = resolve(tree)
        self.assertEqual(tree.body.binding, tree.binding_id)
        self.assertEqual(resolver.bindings[tree.binding_id].kind, "param")

    def test_free_variable_detected(self):
        tree = parse("a + b")
        resolver = resolve(tree)
        self.assertEqual(sorted(n for _, n in resolver.free), ["a", "b"])

    def test_shadowing_records_pair_and_inner_wins(self):
        tree = parse("let x = 1 in let x = 2 in x")
        resolver = resolve(tree)
        outer = tree.binding_id
        inner = tree.body.binding_id
        self.assertNotEqual(outer, inner)
        self.assertIn((inner, outer), resolver.shadow_pairs)
        # The reference resolves to the inner binding.
        ref = tree.body.body
        self.assertEqual(ref.binding, inner)

    def test_rhs_is_resolved_outside_let_scope(self):
        # The x on the RHS refers to the outer x, not the one being defined.
        tree = parse("let x = 1 in let x = x in x")
        resolver = resolve(tree)
        outer = tree.binding_id
        inner = tree.body.binding_id
        self.assertEqual(tree.body.rhs.binding, outer)
        self.assertEqual(tree.body.body.binding, inner)

    def test_coexistence_edges_for_nested_scopes(self):
        tree = parse("let a = 1 in let b = 2 in a + b")
        resolver = resolve(tree)
        a_id = tree.binding_id
        b_id = tree.body.binding_id
        self.assertIn(frozenset((a_id, b_id)), resolver.edges)

    def test_disjoint_scopes_have_no_edge(self):
        tree = parse(
            "let a = 1 in (fun f -> f(a))(fun g -> g(2))"
        )
        resolver = resolve(tree)
        # a is live across both call sides, but the two parameters f and g
        # never coexist (sequential call arguments do not overlap).
        names = {bid: b.name for bid, b in resolver.bindings.items()}
        param_ids = [bid for bid, b in resolver.bindings.items()
                     if b.kind == "param"]
        f_id = next(bid for bid in param_ids if names[bid] == "f")
        g_id = next(bid for bid in param_ids if names[bid] == "g")
        self.assertNotIn(frozenset((f_id, g_id)), resolver.edges)

    def test_same_name_shadow_creates_no_interference_edge(self):
        tree = parse("let x = 1 in let x = 2 in x")
        resolver = resolve(tree)
        ids = list(resolver.bindings)
        # Only shadow pair, no coexistence edge between same-name bindings.
        self.assertEqual(resolver.edges, set())
        self.assertEqual(len(resolver.shadow_pairs), 1)
        self.assertEqual(len(ids), 2)

    def test_three_nested_bindings_form_a_clique(self):
        tree = parse("let a = 1 in let b = 2 in let c = 3 in a + b + c")
        resolver = resolve(tree)
        self.assertEqual(len(resolver.edges), 3)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
