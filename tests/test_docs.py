"""Documentation deliverable checks: README records run method and public API."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(ROOT, "README.md")


class TestReadme(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(README, "r", encoding="utf-8") as fh:
            cls.text = fh.read()

    def test_readme_documents_required_command(self):
        self.assertIn("python3 -m unittest discover -s tests -v", self.text)
        self.assertIn("python3 -m rss_crosscount", self.text)

    def test_readme_documents_public_api(self):
        for name in (
            "RSSCalculator",
            "PrimeField",
            "split_secret",
            "check_distribution_independent",
            "node_pair_distribution",
            "cross_count",
            "synthetic_flags",
            "Analyzer",
            "prepare_mul",
            "deliver_gate",
            "redeliver_gate",
            "accept",
        ):
            self.assertIn(name, self.text, f"README missing API {name}")

    def test_readme_records_validation_scope(self):
        self.assertIn("Ran 44 tests", self.text)
        self.assertIn("小域枚举", self.text)
        self.assertIn("重复投递", self.text)
        self.assertIn("交错", self.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
