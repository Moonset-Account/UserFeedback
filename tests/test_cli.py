"""以子进程方式运行模块入口，验证公开运行方法可用（纯本地、离线）。"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CliSmokeTests(unittest.TestCase):
    def test_demo_module_prints_plan_and_ledgers(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "packing_planner.demo"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("离线安装盘装箱规划结果", proc.stdout)
        self.assertIn("盘上总字节 = 310 B", proc.stdout)
        self.assertIn("edge-a", proc.stdout)
        # 逐步空间账的表头与字典加载/释放事件都应出现在输出中。
        self.assertIn("峰值(容量)", proc.stdout)
        self.assertIn("加载[DA]", proc.stdout)
        self.assertIn("释放[DA,DB]", proc.stdout)

    def test_package_main_entry(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "packing_planner"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("结论：所有机器均可按各自顺序装完", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
