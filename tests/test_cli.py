import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dct_redactor.cli import main
from dct_redactor.geometry import CropRect
from dct_redactor.package import parse_package, render_public
from dct_redactor.publisher import publish
from helpers import gradient_pixels, make_request, mask

WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestCLI(unittest.TestCase):
    def test_publish_and_inspect_via_main(self):
        pixels = gradient_pixels(16, 16, seed=21)
        req = make_request(
            pixels,
            rotation=1,
            crop=CropRect(1, 2, 15, 14),
            masks=(mask(2, 2, 8, 8),),
            gray=33,
        )
        payload = {
            "width": req.source_width,
            "height": req.source_height,
            "quant_table": list(req.quant_table),
            "coeff_grids": [
                [list(row) for row in block] for block in req.coeff_grids
            ],
            "rotation": req.rotation,
            "crop": {
                "x0": req.crop.x0,
                "y0": req.crop.y0,
                "x1": req.crop.x1,
                "y1": req.crop.y1,
            },
            "masks": [
                {"x0": m.x0, "y0": m.y0, "x1": m.x1, "y1": m.y1}
                for m in req.masks
            ],
            "gray": req.gray,
        }
        with tempfile.TemporaryDirectory() as tmp:
            req_path = os.path.join(tmp, "req.json")
            out_path = os.path.join(tmp, "out.pkg")
            with open(req_path, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = main(["publish", req_path, out_path])
            self.assertEqual(rc, 0)
            with open(out_path, "rb") as f:
                data = f.read()
            pkg = parse_package(data)
            self.assertEqual(render_public(pkg), render_public(parse_package(publish(req))))
            with contextlib.redirect_stdout(io.StringIO()):
                rc = main(["inspect", out_path])
            self.assertEqual(rc, 0)

    def test_module_invocation_with_isolated_mode(self):
        # 用 -I 子进程验证隔离模式下 CLI 仍可运行。-I 会忽略 PYTHONPATH
        # 与 cwd 导入路径，因此直接把 cli.py 作为脚本传入，由解释器把
        # 脚本所在目录（dct_redactor 包目录的父级链）解析为包。
        cli_path = os.path.join(WORKSPACE_ROOT, "dct_redactor", "cli.py")
        proc = subprocess.run(
            [sys.executable, "-I", cli_path, "--help"],
            capture_output=True,
            text=True,
            cwd=WORKSPACE_ROOT,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("publish", proc.stdout)


if __name__ == "__main__":
    unittest.main()
