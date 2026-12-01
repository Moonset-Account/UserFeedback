"""Smoke tests for the documented public API and repository layout."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import type_resolver  # noqa: E402


class TestPublicAPI(unittest.TestCase):
    def test_every_exported_name_is_available(self):
        missing = [name for name in type_resolver.__all__ if not hasattr(type_resolver, name)]
        self.assertEqual(missing, [], f"missing exports: {missing}")

    def test_version_string(self):
        self.assertIsInstance(type_resolver.__version__, str)
        self.assertTrue(type_resolver.__version__.count(".") >= 2)

    def test_core_classes_instantiable_end_to_end(self):
        sys_ = type_resolver.TypeSystem(
            [type_resolver.Scalar("int"), type_resolver.Scalar("float")],
            array_depth=1,
        )
        graph = type_resolver.ConversionGraph([("int", "float", 1)])
        sigs = [type_resolver.Signature.parse("echo", ["T"], "T", sig_id="echo")]
        resolver = type_resolver.TypeResolver(sys_, graph, sigs)
        result = resolver.resolve(type_resolver.call("echo", type_resolver.Placeholder("p")))
        self.assertIn(result.status, (
            type_resolver.ResolutionStatus.UNIQUE,
            type_resolver.ResolutionStatus.AMBIGUOUS,
        ))
        self.assertTrue(result.solutions)
        # The call() factory also accepts the dataclass list form.
        result2 = resolver.resolve(type_resolver.Call("echo", [type_resolver.Placeholder("p")]))
        self.assertEqual(result2.best_cost, result.best_cost)

    def test_readme_documents_run_command(self):
        readme = os.path.join(ROOT, "README.md")
        self.assertTrue(os.path.isfile(readme), "README.md must exist at workspace root")
        with open(readme, "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("python3 -m unittest discover -s tests -v", text)
        for token in ("TypeResolver", "ConversionGraph", "Signature", "Placeholder",
                      "GreedySharedParameterConflict", "ResolutionStatus"):
            self.assertIn(token, text, f"README should mention {token}")


if __name__ == "__main__":
    unittest.main()
