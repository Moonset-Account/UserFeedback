import contextlib
import io
import unittest

import _bootstrap  # noqa: F401

import demo  # repo root is inserted by tests/_bootstrap.py


class TestDemoScript(unittest.TestCase):
    def test_build_demo_runtime_roundtrips(self):
        rt, batch = demo.build_demo_runtime()
        originals = dict(batch)
        # The fixture leaves s1 at depth 1 and s2 at depth 2.
        self.assertEqual(rt.samples["s0"].depth, 3)
        self.assertEqual(rt.samples["s1"].depth, 1)
        self.assertEqual(rt.samples["s2"].depth, 2)
        self.assertEqual(rt.samples["s3"].depth, 3)
        self.assertEqual(rt.current_order(), ("s3", "s2", "s0", "s1"))
        for sid, pair in originals.items():
            trail = rt.restore(sid)
            state = rt.samples[sid]
            self.assertEqual((tuple(state.left), tuple(state.right)), pair, sid)
            self.assertGreaterEqual(len(trail), 1)

    def test_main_runs_and_reports_success(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = demo.main()
        output = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("ALL ROUND-TRIPS OK", output)
        self.assertIn("truncation", output)
        self.assertIn("cache_bytes", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
