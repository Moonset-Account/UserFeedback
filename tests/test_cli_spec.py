"""JSON 规格、CLI 主函数与 ``python -m grayscale_preview`` 子进程测试。"""

import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from grayscale_preview import main, load_spec, run_spec  # noqa: E402

SPEC = {
    "image": [
        [0, 1, 2, 3],
        [10, 11, 12, 13],
        [20, 21, 22, 23],
        [30, 31, 32, 33],
    ],
    "secret_regions": [{"y0": 0, "x0": 0, "y1": 2, "x1": 2}],
    "chain": [
        {"op": "crop", "y0": 1, "x0": 1, "y1": 4, "x1": 4},
        {"op": "mirror", "axis": "horizontal"},
        {"op": "filter", "kernel": [[1, 1, 1], [1, 1, 1], [1, 1, 1]]},
        {"op": "sample", "step": 2},
    ],
    "mask_gray": 128,
}


class SpecAndCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._tmp.name)
        self.spec_path = self.tmp / "spec.json"
        self.spec_path.write_text(json.dumps(SPEC, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_load_and_run_spec(self):
        spec = load_spec(self.spec_path)
        result = run_spec(spec)
        self.assertEqual(result.height, 2)
        self.assertEqual(result.width, 2)
        # 与端到端手工场景同构（4x4 裁切+镜像+滤波+隔点）
        self.assertEqual(result.pixels[0][1], 128)
        self.assertTrue(result.mask[0][1])

    def test_main_writes_output_json(self):
        out_path = self.tmp / "out.json"
        rc = main([str(self.spec_path), "-o", str(out_path)])
        self.assertEqual(rc, 0)
        self.assertTrue(out_path.exists())
        data = json.loads(out_path.read_text(encoding="utf-8"))
        # 4x4 原图裁出 3x3 -> 镜像 -> 3x3 均值滤波 -> 步长 2 取样；
        # 四个取样点滤波值手算为 16,15(受影响->128),29,28。
        self.assertEqual(data["pixels"], [[16, 128], [29, 28]])
        self.assertEqual(data["cover_spans"], [{"y": 0, "x0": 1, "x1": 2}])
        self.assertEqual(len(data["stages"]), 4)

    def test_main_stdout_json_and_mask_gray_override(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([str(self.spec_path), "--mask-gray", "200"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["mask_gray"], 200)
        for y, x in data["covered_cells"]:
            self.assertEqual(data["pixels"][y][x], 200)

    def test_missing_spec_raises(self):
        with self.assertRaises(FileNotFoundError):
            main([str(self.tmp / "nope.json")])

    def test_module_subprocess(self):
        out_path = self.tmp / "subprocess-out.json"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "grayscale_preview",
                str(self.spec_path),
                "-o",
                str(out_path),
                "--mask-gray",
                "7",
            ],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            proc.returncode, 0,
            msg=f"stdout={proc.stdout}\nstderr={proc.stderr}",
        )
        data = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(data["mask_gray"], 7)
        self.assertEqual(data["pixels"][0][1], 7)
        self.assertEqual(data["pixels"], [[16, 7], [29, 28]])  # 公开像素不受灰阶参数影响


if __name__ == "__main__":
    unittest.main(verbosity=2)
