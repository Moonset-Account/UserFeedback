"""End-to-end desensitization tests.

Covers the requirements from the task statement:
* consistent placeholders for all references of one definition;
* shadowing and every public reference keep their original binding;
* non-coexisting names may share a placeholder (minimum count verified);
* coexisting names must differ;
* a public identifier literally named like a placeholder is handled;
* escaped quotes round-trip and never leak the secret;
* the generated text contains none of the original secret values;
* the generated text re-parses to identical structure and bindings.
"""

import unittest

from desensitizer import (
    DesensitizeError,
    desensitize,
    parse,
    resolve,
    verify_output,
)
from desensitizer.lexer import tokenize


def identifiers(text):
    return {t.text for t in tokenize(text) if t.kind == "IDENT"}


class TestBasicSanitization(unittest.TestCase):
    def test_name_and_literal_are_replaced_and_verified(self):
        source = 'let token = "s3cr3t" in f(token + 1)'
        result = desensitize(
            source,
            restricted_names=["token"],
            restricted_literals=["s3cr3t"],
        )
        self.assertNotIn("token", identifiers(result.text))
        self.assertNotIn("s3cr3t", result.text)
        self.assertEqual(result.min_name_placeholders, 1)
        self.assertEqual(result.min_total_placeholders, 2)
        self.assertTrue(result.verify_report["reparsed_ok"])
        # The public callee f and the number stay untouched.
        self.assertIn("f", identifiers(result.text))
        self.assertIn("1", result.text)

    def test_all_references_of_one_definition_share_placeholder(self):
        source = "let a = 1 in a + a + a"
        result = desensitize(source, restricted_names=["a"])
        self.assertEqual(identifiers(result.text), {result.name_placeholders["a"]})
        self.assertEqual(result.text.count(result.name_placeholders["a"]), 4)

    def test_public_names_and_free_variables_are_kept(self):
        source = "let pub = 1 in pub + free_var"
        result = desensitize(source, restricted_names=[])
        self.assertEqual(result.free_variables, ["free_var"])
        self.assertIn("pub", result.text)
        self.assertIn("free_var", result.text)

    def test_reparse_binds_every_reference_to_the_same_definition(self):
        source = "let a = 1 in let b = a + 2 in b + a"
        result = desensitize(source, restricted_names=["a", "b"])
        original = resolve(parse(source))
        reparsed = resolve(parse(result.text))
        # Reference count and binding partition must match.
        orig_refs = [r.binding for r in original.refs if r.binding is not None]
        new_refs = [r.binding for r in reparsed.refs if r.binding is not None]
        self.assertEqual(len(orig_refs), len(new_refs))
        orig_partitions = {}
        for ref, bid in zip(original.refs, reparsed.refs):
            if ref.binding is None:
                self.assertIsNone(bid.binding)
                continue
            key = ref.binding
            mapped = orig_partitions.setdefault(key, bid.binding)
            self.assertEqual(mapped, bid.binding)


class TestScopeInterference(unittest.TestCase):
    def test_disjoint_scopes_share_one_placeholder(self):
        # Parameters f and g are never simultaneously visible -> 1 placeholder.
        source = "(fun f -> f(1))(fun g -> g(2))"
        result = desensitize(source, restricted_names=["f", "g"])
        self.assertEqual(result.min_name_placeholders, 1)
        self.assertEqual(len(set(result.name_placeholders.values())), 1)
        self.assertEqual(result.interference_edges, [])

    def test_nested_coexisting_names_need_distinct_placeholders(self):
        source = "let a = 1 in let b = 2 in a + b"
        result = desensitize(source, restricted_names=["a", "b"])
        self.assertEqual(result.min_name_placeholders, 2)
        self.assertNotEqual(
            result.name_placeholders["a"], result.name_placeholders["b"]
        )

    def test_three_nested_bindings_form_a_clique_of_three(self):
        source = "let a = 1 in let b = 2 in let c = 3 in a + b + c"
        result = desensitize(source, restricted_names=["a", "b", "c"])
        self.assertEqual(result.min_name_placeholders, 3)
        self.assertEqual(len(set(result.name_placeholders.values())), 3)

    def test_diamond_scope_shape_needs_two(self):
        # a visible in both branches; b and c never coexist.
        source = (
            "let a = 1 in "
            "(fun b -> b(a))(0) + (fun c -> c(a))(0)"
        )
        result = desensitize(source, restricted_names=["a", "b", "c"])
        self.assertEqual(result.min_name_placeholders, 2)
        self.assertEqual(
            result.name_placeholders["b"], result.name_placeholders["c"]
        )
        self.assertNotEqual(
            result.name_placeholders["a"], result.name_placeholders["b"]
        )

    def test_function_call_arguments_do_not_overlap(self):
        # Two separate single-argument calls; parameters x and y never
        # coexist, while the public callee apply is preserved.
        source = "apply(fun x -> x) + apply(fun y -> y)"
        result = desensitize(source, restricted_names=["x", "y"])
        self.assertEqual(result.min_name_placeholders, 1)
        self.assertIn("apply", result.text)


class TestShadowing(unittest.TestCase):
    def test_shadowed_same_name_gets_one_consistent_placeholder(self):
        source = "let x = 1 in let x = x + 1 in x"
        result = desensitize(source, restricted_names=["x"])
        self.assertEqual(result.min_name_placeholders, 1)
        placeholder = result.name_placeholders["x"]
        # Definition x twice, RHS reference and body reference -> 4 mentions.
        self.assertEqual(result.text.count(placeholder), 4)
        self.assertNotIn("x", identifiers(result.text))
        self.assertEqual(result.verify_report["shadow_pairs"], 1)

    def test_shadow_of_a_public_name_by_a_restricted_one(self):
        source = "let z = 1 in let z = z + 2 in z"
        result = desensitize(source, restricted_names=["z"])
        # All bindings named z are restricted; the outer one is shadowed.
        self.assertEqual(result.min_name_placeholders, 1)
        self.assertNotIn("z", identifiers(result.text))
        # The shadow pair survives re-parsing.
        reparsed = resolve(parse(result.text))
        self.assertEqual(len(reparsed.shadow_pairs), 1)

    def test_shadow_across_disjoint_branches_still_one_placeholder(self):
        source = (
            "let k = 1 in "
            "(fun k -> k(0))(2) + (fun k -> k(0))(3)"
        )
        result = desensitize(source, restricted_names=["k"])
        self.assertEqual(result.min_name_placeholders, 1)
        # Outer let plus two parameters = three definition sites, all renamed.
        self.assertNotIn("k", identifiers(result.text))


class TestPlaceholderCollisions(unittest.TestCase):
    def test_public_identifier_named_placeholder_is_not_captured(self):
        source = "let PLACEHOLDER = 1 in let secret = 2 in PLACEHOLDER + secret"
        result = desensitize(source, restricted_names=["secret"])
        # The default placeholder name collides with a public identifier,
        # so a fresh alternative must be chosen.
        self.assertNotEqual(result.name_placeholders["secret"], "PLACEHOLDER")
        self.assertIn("PLACEHOLDER", result.text)  # public name preserved
        # Re-parse: the public PLACEHOLDER reference must stay free of capture.
        report = verify_output(
            source, result.text, restricted_names=["secret"]
        )
        self.assertTrue(report["reparsed_ok"])

    def test_many_collisions_consume_numbered_suffixes(self):
        source = (
            "let PLACEHOLDER = 1 in "
            "let PLACEHOLDER_2 = 2 in "
            "let PLACEHOLDER_3 = 3 in let secret = 4 in secret"
        )
        result = desensitize(source, restricted_names=["secret"])
        # PLACEHOLDER, _2 and _3 are taken by public names; the sanitizer
        # must keep skipping until a free name is found.
        replacement = result.name_placeholders["secret"]
        self.assertTrue(replacement.startswith("PLACEHOLDER"))
        self.assertNotIn(replacement, ("PLACEHOLDER", "PLACEHOLDER_2",
                                       "PLACEHOLDER_3"))
        self.assertNotIn("secret", identifiers(result.text))
        # All three public definitions keep their exact identifiers.
        for public in ("PLACEHOLDER", "PLACEHOLDER_2", "PLACEHOLDER_3"):
            self.assertIn(public, result.text)


class TestEscapedStrings(unittest.TestCase):
    def test_escaped_quote_secret_is_fully_removed(self):
        source = r'let p = "tok=\"abc\"" in p'
        result = desensitize(
            source,
            restricted_names=["p"],
            restricted_literals=['tok="abc"'],
        )
        self.assertNotIn('abc', result.text)
        self.assertNotIn('tok=', result.text)
        self.assertNotIn("p", identifiers(result.text))
        # The output itself contains a well-formed quoted placeholder.
        self.assertIn('"SECRET_LITERAL"', result.text)
        self.assertTrue(result.verify_report["reparsed_ok"])

    def test_multiple_occurrences_of_same_literal_share_placeholder(self):
        source = 'let a = "pw" in "pw" + a'
        result = desensitize(
            source, restricted_names=["a"], restricted_literals=["pw"]
        )
        self.assertEqual(result.text.count("SECRET_LITERAL"), 2)
        self.assertEqual(len(result.literal_placeholders), 1)

    def test_distinct_literals_get_distinct_placeholders(self):
        source = '"one" + "two"'
        result = desensitize(
            source, restricted_literals=["one", "two"]
        )
        self.assertEqual(len(result.literal_placeholders), 2)
        self.assertEqual(result.min_total_placeholders, 2)

    def test_literal_placeholder_name_collision_is_avoided(self):
        source = 'let SECRET_LITERAL = 1 in SECRET_LITERAL + "pw"'
        result = desensitize(
            source, restricted_literals=["pw"]
        )
        # The public identifier keeps its name; the literal placeholder must
        # move to a fresh identifier rather than capture it.
        self.assertIn("SECRET_LITERAL", result.text)
        self.assertNotEqual(
            result.literal_placeholders["pw"], "SECRET_LITERAL"
        )
        self.assertNotIn("pw", result.text)
        self.assertTrue(result.verify_report["reparsed_ok"])

    def test_unrestricted_string_with_escapes_round_trips(self):
        source = r'"line1\nline2\ttab\"quote"'
        result = desensitize(source)
        reparsed = parse(result.text)
        self.assertEqual(reparsed.raw, 'line1\nline2\ttab"quote')

    def test_empty_string_literal_is_replaceable(self):
        source = 'let a = "" in a + ""'
        result = desensitize(
            source, restricted_names=["a"], restricted_literals=[""]
        )
        # Both empty literals are replaced; no empty quoted string remains.
        self.assertNotIn('""', result.text)
        self.assertEqual(result.text.count("SECRET_LITERAL"), 2)
        self.assertTrue(result.verify_report["reparsed_ok"])

    def test_secret_that_is_substring_of_public_string(self):
        # The literal "abc" is secret; a public string merely contains it.
        # Token-level comparison must accept the public string while still
        # replacing every literal that equals the secret exactly.
        source = '"xabcx" + "abc"'
        result = desensitize(source, restricted_literals=["abc"])
        self.assertNotIn('"abc"', result.text)
        # The unrelated public string survives verbatim (re-escaped).
        self.assertIn('"xabcx"', result.text)
        self.assertTrue(result.verify_report["reparsed_ok"])


class TestLeakAndFailureCases(unittest.TestCase):
    def test_output_contains_no_secret_substring(self):
        source = 'let password = "hunter2hunter2" in password'
        result = desensitize(
            source,
            restricted_names=["password"],
            restricted_literals=["hunter2hunter2"],
        )
        self.assertNotIn("password", result.text)
        self.assertNotIn("hunter2", result.text)

    def test_restricted_free_variable_is_rejected(self):
        source = "mystery + 1"
        with self.assertRaises(DesensitizeError):
            desensitize(source, restricted_names=["mystery"])

    def test_tampered_output_fails_verification(self):
        source = "let a = 1 in a + 2"
        result = desensitize(source, restricted_names=["a"])
        tampered = result.text.replace(
            result.name_placeholders["a"], "a", 1
        )
        with self.assertRaises(DesensitizeError):
            verify_output(source, tampered, restricted_names=["a"])

    def test_duplicate_restricted_inputs_rejected(self):
        with self.assertRaises(DesensitizeError):
            desensitize("1", restricted_names=["a", "a"])
        with self.assertRaises(DesensitizeError):
            desensitize('"x"', restricted_literals=["x", "x"])

    def test_unused_restrictions_are_reported_not_leaked(self):
        source = "let a = 1 in a"
        result = desensitize(
            source,
            restricted_names=["a", "ghost"],
            restricted_literals=["nowhere"],
        )
        self.assertIn("ghost", result.verify_report["restricted_names_unused"])
        self.assertIn(
            "nowhere", result.verify_report["restricted_literals_unused"]
        )

    def test_program_without_bindings_round_trips(self):
        # No let/fun at all: free variables and literals must survive.
        source = "free_fn(1) + 2 + \"keep me\""
        result = desensitize(source)
        self.assertEqual(result.min_name_placeholders, 0)
        self.assertIn("free_fn", result.text)
        self.assertIn("keep me", result.text)
        self.assertTrue(result.verify_report["reparsed_ok"])


class TestComplexInterleaving(unittest.TestCase):
    def test_mixed_public_private_nested_program(self):
        # The language has single-argument calls, so a two-argument call is
        # modeled as curried application call(a)(b).
        source = (
            "let api_key = \"k-1234\" in "
            "let host = \"example.internal\" in "
            "fun req -> (call(host)(api_key + req)) + "
            "((fun api_key -> call(api_key)(req))(\"rotated\"))"
        )
        result = desensitize(
            source,
            restricted_names=["api_key", "req"],
            restricted_literals=["k-1234", "rotated"],
        )
        # host is a public definition and keeps its name.
        self.assertIn("host", result.text)
        # Secrets are gone.
        for secret in ("api_key", "req", "k-1234", "rotated"):
            self.assertNotIn(secret, result.text)
        # api_key (outer) and req coexist -> different placeholders;
        # the inner api_key shadows the outer one and reuses its placeholder.
        self.assertEqual(result.min_name_placeholders, 2)
        self.assertTrue(result.verify_report["reparsed_ok"])
        self.assertEqual(result.verify_report["shadow_pairs"], 1)
        # Two distinct secret literals -> two literal placeholders.
        self.assertEqual(len(result.literal_placeholders), 2)
        self.assertEqual(result.min_total_placeholders, 4)

    def test_deep_chain_reuses_colors_after_scopes_close(self):
        # Sequential lets: each new binding only coexists with the previous
        # one, producing a path graph -> 2 colors regardless of depth.
        source = (
            "let s1 = 1 in let s2 = 2 in let s3 = 3 in "
            "let s4 = 4 in s1 + s2 + s3 + s4"
        )
        # Note: all four are live together at the final sum -> clique of 4.
        result = desensitize(
            source, restricted_names=["s1", "s2", "s3", "s4"]
        )
        self.assertEqual(result.min_name_placeholders, 4)

        # Contrast: sequential function parameters never coexist -> 1 color.
        source2 = (
            "(fun s1 -> s1)(1) + (fun s2 -> s2)(2) + "
            "(fun s3 -> s3)(3) + (fun s4 -> s4)(4)"
        )
        result2 = desensitize(
            source2, restricted_names=["s1", "s2", "s3", "s4"]
        )
        self.assertEqual(result2.min_name_placeholders, 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
