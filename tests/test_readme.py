"""Documentation guard: README must describe the public API and test command."""

from __future__ import annotations

import os
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)


class TestReadme(unittest.TestCase):
    def test_readme_documents_api_run_and_verification(self):
        readme_path = os.path.join(ROOT, "README.md")
        self.assertTrue(os.path.isfile(readme_path), "README.md is required")
        with open(readme_path, "r", encoding="utf-8") as handle:
            text = handle.read()
        required_tokens = [
            "generate_codebook",
            "CodebookResult",
            "verify_codebook",
            "min_words_per_vector",
            "reverse_query_table",
            "encoded_category_counts",
            "python3 -m unittest discover -s tests",
            "python3 codebook.py",
            "验证范围",
        ]
        missing = [token for token in required_tokens if token not in text]
        self.assertEqual(missing, [], f"README missing documentation for: {missing}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
