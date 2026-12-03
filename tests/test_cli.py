"""End-to-end CLI test: the documented module entry point must run and
print the canonical selection and the concrete missing-row proof."""

import subprocess
import sys
import unittest
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent


class TestCliDemo(unittest.TestCase):
    def test_module_entry_point(self):
        completed = subprocess.run(
            [sys.executable, "-m", "access_path_planner"],
            cwd=WORKSPACE_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(
            completed.returncode, 0,
            msg=f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        output = completed.stdout
        self.assertIn("SELECTED: merge indexes (idx_x_nonneg, idx_x_null)", output)
        self.assertIn("MERGE[idx_x_nonneg, idx_x_null]                     13.0  COMPLETE",
                      output)
        self.assertIn("legal row (id=1, x=None)", output)
        self.assertIn("legal row (id=1, x=0)", output)
        self.assertIn("missing_pks=[2]", output)
        # Every one of the 16 bindings is reported OK.
        self.assertEqual(output.count("[OK ]"), 16)
        self.assertNotIn("[BAD]", output)


if __name__ == "__main__":
    unittest.main()
