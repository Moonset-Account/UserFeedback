"""Run the docstring examples of the public package as tests."""

from __future__ import annotations

import doctest
import importlib
import unittest


class DocstringTests(unittest.TestCase):
    def test_package_docstring_examples(self):
        module = importlib.import_module("cooling_maintenance")
        results = doctest.testmod(module, verbose=False)
        self.assertGreater(results.attempted, 0)
        self.assertEqual(results.failed, 0)


if __name__ == "__main__":
    unittest.main()
