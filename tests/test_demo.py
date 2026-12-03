"""Run the shipped synthetic demo as an executable verification path."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rss_crosscount.demo import run_demo


class TestDemo(unittest.TestCase):
    def test_run_demo_reports_success(self):
        report = run_demo()
        self.assertEqual(report["cross"]["cross_residue"], report["cross"]["cross_exact"] % 13)
        self.assertEqual(report["wrap"]["residue"], 1)
        self.assertEqual(report["interleave"]["line_a"], 12 % 7)
        self.assertEqual(report["interleave"]["line_b"], 10 % 7)
        self.assertEqual(report["interleave"]["duplicates"], 6)
        for p, verdict in report["enumeration"].items():
            self.assertTrue(verdict["ok"], p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
