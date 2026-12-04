#!/usr/bin/env python3
"""本地合成数据端到端演示（不联网、不安装依赖）。

运行方式（在工作区根目录）：
    python3 examples/synthetic_demo.py

内容：
1. 两个手工场景（正常分组求和；共享中间项 + 同目标可选实现 + 交错）；
2. 多个随机可解规格的规划与多份合成明文复算；
3. 所有断言通过才以 0 退出，否则打印失败并以 1 退出。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许直接以脚本路径运行：把工作区根目录加入 sys.path。
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ringplanner import (  # noqa: E402
    group_sum_spec,
    plan,
    random_circuit_spec,
    replay_plan,
    sharing_spec,
    synthetic_plaintext,
)


def check_builtin() -> int:
    failures = 0

    spec = group_sum_spec()
    result = plan(spec)
    assert result.ok and result.best is not None, result.reason
    p = result.best
    print(f"[group_sum] configs={result.configs_evaluated} "
          f"feasible={result.configs_feasible} rotations={p.cost_rotations} "
          f"steps={len(p.steps)}")
    assert p.cost_rotations == 4, p.cost_rotations
    for kind in ("group", "random", "edge"):
        pt = synthetic_plaintext(8, kind=kind, seed=7)
        rep = replay_plan(p, pt)
        assert rep.ok, (kind, rep.report.zero_violations,
                        [r for r in rep.report.check_results if not r.ok])
    pt = [10, 20, 30, 40, 50, 60, 70, 80]
    rep = replay_plan(p, pt)
    assert rep.env["result"][4] == 30 and rep.env["result"][5] == 70
    print("[group_sum] 三份合成明文（group/random/edge）复算全部通过；"
          "样例 result[4]=30 result[5]=70")

    spec2 = sharing_spec()
    r2 = plan(spec2)
    assert r2.ok and r2.best is not None, r2.reason
    p2 = r2.best
    print(f"[sharing] configs={r2.configs_evaluated} feasible={r2.configs_feasible} "
          f"rotations={p2.cost_rotations} order={p2.ordered_ids}")
    assert p2.cost_rotations == 2
    assert p2.ordered_ids == (
        "m_a", "m_b", "m_c", "r_ra_direct", "r_rb", "add_oa", "add_ob"
    ), p2.ordered_ids
    assert "r_ra_via" not in p2.ordered_ids and "add_ob_bad" not in p2.ordered_ids
    rep2 = replay_plan(p2, [100, 200, 300, 400])
    assert rep2.ok
    assert rep2.env["out_a"][2] == 300 and rep2.env["out_b"][2] == 400
    print("[sharing] 共享轮换 ra 仅执行一次并被两个 add 引用；复算 "
          "out_a[2]=300 out_b[2]=400 通过")
    return failures


def check_random(seeds: range) -> int:
    failures = 0
    for seed in seeds:
        spec = random_circuit_spec(seed)
        result = plan(spec)
        if not result.ok or result.best is None:
            print(f"[random seed={seed}] 规划失败: {result.reason}")
            failures += 1
            continue
        p = result.best
        # 生成器内置电路本身是一个可行配置，因此最优轮换数不会超过内置电路；
        # 最优性的独立交叉校验见 tests/test_optimality_crosscheck.py。
        for k in range(3):
            pt = synthetic_plaintext(spec.n_slots, kind="random", seed=1000 + seed * 7 + k)
            rep = replay_plan(p, pt)
            if not rep.ok:
                print(f"[random seed={seed}] 明文复算失败: "
                      f"{rep.report.zero_violations}")
                failures += 1
                break
        else:
            print(f"[random seed={seed}] n={spec.n_slots} candidates={len(spec.productions)} "
                  f"configs={result.configs_evaluated} best_rotations={p.cost_rotations} "
                  f"复算通过")
    return failures


def main() -> int:
    print("### ringplanner 本地合成数据演示（纯标准库，无网络）")
    failures = check_builtin()
    failures += check_random(range(20))
    if failures:
        print(f"演示失败：{failures} 项")
        return 1
    print("全部演示断言通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
