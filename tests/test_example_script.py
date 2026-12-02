"""Run examples/quickstart.py as a subprocess to guard the documented demo."""

import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ExampleScriptTests(unittest.TestCase):
    def test_quickstart_runs_and_covers_scenarios(self):
        script = os.path.join(ROOT, "examples", "quickstart.py")
        self.assertTrue(os.path.isfile(script))
        proc = subprocess.run(
            [sys.executable, script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"quickstart failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        output = proc.stdout
        self.assertIn("Two beams: same visible text", output)
        self.assertIn("beam A: visible='汉' used=3 remaining=3", output)
        self.assertIn("beam B: visible='汉' used=5 remaining=1", output)
        self.assertIn("Grammar-completable residual that the vocab cannot assemble", output)
        self.assertIn("path=(0, 9, 8, 6)", output)  # cross-boundary token path
        self.assertIn("mask at residual: byte_ids=() eos=False completions=0", output)
        self.assertIn("Demo finished.", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
