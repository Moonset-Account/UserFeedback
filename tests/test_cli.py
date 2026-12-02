"""CLI tests: pack / check / serve against real files on disk."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from adapter_packager import cli


def _spec(shared_slots=None, extra_layer=None):
    spec = {
            "layers": [
                    {
                            "name": "A",
                            "adapters": [
                                    {"a": [[1], [0]], "b": [[1, 2]], "coefficient": "1/2"},
                                    {"a": [[1], [0]], "b": [[2, 4]], "coefficient": "-1/4"},
                                    {"a": [[1], [0]], "b": [[0, 1]], "coefficient": "3"},
                            ],
                    },
                    {
                            "name": "B",
                            "adapters": [
                                    {"a": [[0], [1]], "b": [[3, 5]]},
                            ],
                    },
            ],
            "groups": [
                    {"name": "g", "layers": ["A", "B"], "slots": shared_slots},
            ],
    }
    if extra_layer is not None:
        spec["layers"].append(extra_layer)
    return spec


class CliPackTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="packager-test-")

    def tearDown(self):
        for name in os.listdir(self.tmpdir):
            os.unlink(os.path.join(self.tmpdir, name))
        os.rmdir(self.tmpdir)

    def _write(self, name, payload):
        path = os.path.join(self.tmpdir, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        return path

    def test_pack_writes_bundle_that_serves(self):
        spec_path = self._write("spec.json", _spec())
        out_path = os.path.join(self.tmpdir, "bundle.json")
        exit_code = cli.main(["pack", spec_path, "--out", out_path])
        self.assertEqual(exit_code, 0)
        self.assertTrue(os.path.exists(out_path))
        with open(out_path, encoding="utf-8") as handle:
            payload = json.load(handle)
        self.assertEqual(payload["format"], "shared-adapter-bundle/1")
        self.assertEqual(len(payload["groups"]), 1)

    def test_pack_to_stdout(self):
        spec_path = self._write("spec.json", _spec())
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = cli.main(["pack", spec_path])
        self.assertEqual(exit_code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["format"], "shared-adapter-bundle/1")

    def test_shortfall_exits_three_and_reports_columns(self):
        spec = _spec()
        spec["groups"] = [{"name": "g", "layers": ["A", "B"], "slots": 1}]
        spec_path = self._write("spec.json", spec)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            exit_code = cli.main(["pack", spec_path, "--out", os.path.join(self.tmpdir, "x.json")])
        self.assertEqual(exit_code, 3)
        self.assertIn("unfit", stderr.getvalue())
        self.assertIn("layer 'B' input column 0", stderr.getvalue())

    def test_check_reports_ok(self):
        spec_path = self._write("spec.json", _spec())
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = cli.main(["check", spec_path])
        self.assertEqual(exit_code, 0)
        self.assertIn("ok:", buffer.getvalue())
        self.assertIn("A", buffer.getvalue())

    def test_check_shortfall_exits_three(self):
        spec = _spec()
        spec["groups"] = [{"name": "g", "layers": ["A", "B"], "slots": 1}]
        spec_path = self._write("spec.json", spec)
        with redirect_stderr(io.StringIO()):
            exit_code = cli.main(["check", spec_path])
        self.assertEqual(exit_code, 3)

    def test_invalid_spec_exits_two(self):
        spec_path = self._write("spec.json", {"layers": []})
        with redirect_stderr(io.StringIO()):
            exit_code = cli.main(["pack", spec_path])
        self.assertEqual(exit_code, 2)

    def test_serve_subcommand_emits_rational_strings(self):
        spec_path = self._write("spec.json", _spec())
        bundle_path = os.path.join(self.tmpdir, "bundle.json")
        self.assertEqual(cli.main(["pack", spec_path, "--out", bundle_path]), 0)
        inputs_path = self._write("inputs.json", [[1, 2], [3, 4]])
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = cli.main(["serve", bundle_path, "--layer", "A", "--inputs", inputs_path])
        self.assertEqual(exit_code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["layer"], "A")
        # Layer A net difference is [[0, 3], [0, 0]]: the first two adapters
        # cancel exactly and only the third survives.  On X = [[1, 2], [3, 4]]
        # (one input vector per column) the served output is [[9, 12], [0, 0]].
        self.assertEqual(payload["output"], [["9", "12"], ["0", "0"]])


if __name__ == "__main__":
    unittest.main()
